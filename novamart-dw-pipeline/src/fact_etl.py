"""Fact ETL class for loading novamart_dw.Fact_Sales.

Handles:
  - Extracting joined Orders + Order_Items from novamart_oltp.
  - Cleaning invalid negative discount_amount values (clamped to 0.00 and logged).
  - Computing total_revenue = max(0.00, quantity * unit_price - discount_amount).
  - Resolving duplicate OLTP customer_ids via the alias map from CustomerETL.
  - Mapping natural keys to warehouse surrogate keys with unknown-member fallbacks.
  - Referential integrity validation before loading.
  - Idempotent upserts keyed by UNIQUE(order_item_id).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from src.base_etl import BaseETL
from src.db_manager import DataLoadError, DatabaseManager, TransformationError

UNKNOWN_SURROGATE_KEY = -1
UNKNOWN_DATE_KEY = 19000101


def to_date_key(value: Any) -> int:
    """Convert a date/datetime/ISO-string value into a YYYYMMDD integer key."""
    if value is None:
        return UNKNOWN_DATE_KEY
    if isinstance(value, datetime):
        return int(value.date().strftime("%Y%m%d"))
    if isinstance(value, date):
        return int(value.strftime("%Y%m%d"))
    text = str(value).strip()
    if len(text) >= 10:
        try:
            dt = date.fromisoformat(text[:10])
            return int(dt.strftime("%Y%m%d"))
        except ValueError:
            return UNKNOWN_DATE_KEY
    return UNKNOWN_DATE_KEY


class SalesETL(BaseETL):
    """Extracts operational order line items and loads novamart_dw.Fact_Sales."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        customer_alias_map: dict[int, int] | None = None,
    ) -> None:
        super().__init__(db_manager, job_name="SalesETL")
        self._customer_alias_map = customer_alias_map or {}

    def extract(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                oi.order_item_id,
                o.order_id,
                o.order_date,
                o.customer_id,
                o.store_id,
                o.order_channel,
                oi.product_id,
                oi.quantity,
                oi.unit_price,
                oi.discount_amount
            FROM Order_Items AS oi
            INNER JOIN Orders AS o
                ON oi.order_id = o.order_id
            ORDER BY oi.order_item_id
        """
        rows = self.db_manager.fetch_all("oltp", query)
        self._metrics.rows_extracted = len(rows)
        return rows

    def _load_surrogate_key_maps(
        self,
    ) -> tuple[set[int], dict[int, int], dict[int, int], dict[int, int]]:
        """Fetch current natural-key -> surrogate-key lookup maps from novamart_dw."""
        date_rows = self.db_manager.fetch_all("olap", "SELECT date_key FROM Dim_Date")
        customer_rows = self.db_manager.fetch_all(
            "olap",
            "SELECT customer_id, customer_key FROM Dim_Customer WHERE is_current = 1",
        )
        product_rows = self.db_manager.fetch_all(
            "olap", "SELECT product_id, product_key FROM Dim_Product"
        )
        store_rows = self.db_manager.fetch_all(
            "olap", "SELECT store_id, store_key FROM Dim_Store"
        )

        valid_dates = {int(r["date_key"]) for r in date_rows}
        customer_map = {int(r["customer_id"]): int(r["customer_key"]) for r in customer_rows}
        product_map = {int(r["product_id"]): int(r["product_key"]) for r in product_rows}
        store_map = {int(r["store_id"]): int(r["store_key"]) for r in store_rows}
        return valid_dates, customer_map, product_map, store_map

    def transform(self, raw_data: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        if not raw_data:
            self._metrics.rows_cleaned = 0
            return []

        valid_dates, customer_map, product_map, store_map = self._load_surrogate_key_maps()
        if not valid_dates:
            raise TransformationError(
                "Dim_Date is empty. Populate Dim_Date before running SalesETL."
            )

        transformed: list[tuple[Any, ...]] = []
        seen_item_ids: set[int] = set()
        negative_discount_count = 0
        unknown_member_refs = 0

        for row in raw_data:
            order_item_id = int(row["order_item_id"])
            if order_item_id in seen_item_ids:
                self._metrics.duplicates_removed += 1
                continue
            seen_item_ids.add(order_item_id)

            order_id = int(row["order_id"])
            quantity = int(row["quantity"])
            if quantity <= 0:
                self._metrics.invalid_records += 1
                self._logger.warning(
                    "Skipping order_item_id=%d with invalid quantity=%d.",
                    order_item_id,
                    quantity,
                )
                continue

            unit_price = float(row["unit_price"])
            if unit_price < 0:
                self._metrics.invalid_records += 1
                self._logger.warning(
                    "Clamping negative unit_price=%.2f to 0.00 for order_item_id=%d.",
                    unit_price,
                    order_item_id,
                )
                unit_price = 0.00

            discount_amount = float(row["discount_amount"])
            if discount_amount < 0:
                negative_discount_count += 1
                self._metrics.invalid_records += 1
                self._logger.warning(
                    "Negative discount_amount=%.2f detected for order_item_id=%d; converting to 0.00.",
                    discount_amount,
                    order_item_id,
                )
                discount_amount = 0.00

            gross_amount = quantity * unit_price
            if discount_amount > gross_amount:
                self._metrics.invalid_records += 1
                self._logger.warning(
                    "Discount (%.2f) exceeds gross amount (%.2f) for order_item_id=%d; capping discount.",
                    discount_amount,
                    gross_amount,
                    order_item_id,
                )
                discount_amount = gross_amount

            total_revenue = round(max(0.00, gross_amount - discount_amount), 2)

            # Date key mapping with fallback to unknown date sentinel
            date_key = to_date_key(row.get("order_date"))
            if date_key not in valid_dates:
                unknown_member_refs += 1
                date_key = UNKNOWN_DATE_KEY

            # Resolve deduplicated customer natural ID -> surrogate key
            raw_customer_id = int(row["customer_id"])
            canonical_customer_id = self._customer_alias_map.get(raw_customer_id, raw_customer_id)
            customer_key = customer_map.get(canonical_customer_id, UNKNOWN_SURROGATE_KEY)
            if customer_key == UNKNOWN_SURROGATE_KEY:
                unknown_member_refs += 1

            product_key = product_map.get(int(row["product_id"]), UNKNOWN_SURROGATE_KEY)
            if product_key == UNKNOWN_SURROGATE_KEY:
                unknown_member_refs += 1

            store_key = store_map.get(int(row["store_id"]), UNKNOWN_SURROGATE_KEY)
            if store_key == UNKNOWN_SURROGATE_KEY:
                unknown_member_refs += 1

            order_channel = str(row.get("order_channel") or "In-Store").strip().title()
            if order_channel == "In-Store":
                order_channel = "In-Store"

            transformed.append(
                (
                    order_item_id,
                    order_id,
                    date_key,
                    customer_key,
                    product_key,
                    store_key,
                    order_channel,
                    quantity,
                    round(unit_price, 2),
                    round(discount_amount, 2),
                    total_revenue,
                )
            )

        self._metrics.rows_cleaned = len(transformed)
        self._logger.info(
            "[SalesETL] Quality summary: negative_discounts_fixed=%d, unknown_dim_refs=%d",
            negative_discount_count,
            unknown_member_refs,
        )
        return transformed

    def load(self, transformed_data: list[tuple[Any, ...]]) -> int:
        if not transformed_data:
            return 0
        sql = """
            INSERT INTO Fact_Sales (
                order_item_id, order_id, date_key, customer_key, product_key,
                store_key, order_channel, quantity_sold, unit_price,
                discount_amount, total_revenue
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                order_id        = VALUES(order_id),
                date_key        = VALUES(date_key),
                customer_key    = VALUES(customer_key),
                product_key     = VALUES(product_key),
                store_key       = VALUES(store_key),
                order_channel   = VALUES(order_channel),
                quantity_sold   = VALUES(quantity_sold),
                unit_price      = VALUES(unit_price),
                discount_amount = VALUES(discount_amount),
                total_revenue   = VALUES(total_revenue)
        """
        try:
            with self.db_manager.transaction("olap") as cursor:
                cursor.executemany(sql, transformed_data)
            return len(transformed_data)
        except Exception as exc:
            raise DataLoadError(f"Failed to load Fact_Sales: {exc}") from exc
