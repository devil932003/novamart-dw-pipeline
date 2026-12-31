"""Main orchestration entrypoint for the NovaMart OLTP-to-OLAP ETL Pipeline.

Execution Sequence:
  1. Configure structured file + console logging (logs/novamart_etl.log).
  2. Initialize DatabaseManager connection pools from environment variables.
  3. Verify required OLTP and OLAP schemas/tables exist.
  4. Populate Dim_Date (calendar dimension).
  5. Load Dim_Store, Dim_Product, and Dim_Customer (with deduplication & SCD Type 2).
  6. Load Fact_Sales using natural-to-surrogate key mappings and duplicate alias map.
  7. Validate warehouse referential integrity and row counts.
  8. Log overall execution metrics and release database pool resources safely.

Transaction Note:
  Each ETL job commits its own target table load independently inside a
  DatabaseManager.transaction() block. The overall pipeline is idempotent and
  restartable (re-running will not create duplicate Fact_Sales or dimension
  rows), but is NOT a single distributed atomic transaction across all tables.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path when executed directly (python src/main.py)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.base_etl import ETLMetrics
from src.db_manager import DatabaseManager, ETLException
from src.dimension_etl import CustomerETL, DateDimensionETL, ProductETL, StoreETL
from src.fact_etl import SalesETL

REQUIRED_OLTP_TABLES = [
    "Categories",
    "Stores",
    "Products",
    "Customers",
    "Orders",
    "Order_Items",
]
REQUIRED_OLAP_TABLES = [
    "Dim_Date",
    "Dim_Customer",
    "Dim_Product",
    "Dim_Store",
    "Fact_Sales",
]


def configure_logging(log_dir: Path | None = None) -> Path:
    """Configure root logger to write to both logs/novamart_etl.log and stdout."""
    target_dir = log_dir or (PROJECT_ROOT / "logs")
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / "novamart_etl.log"

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    return log_path


def validate_warehouse_integrity(db_manager: DatabaseManager, logger: logging.Logger) -> dict[str, Any]:
    """Run post-load data warehouse integrity and reconciliation checks."""
    checks: dict[str, Any] = {
        "oltp_order_items": int(
            db_manager.fetch_scalar("oltp", "SELECT COUNT(*) FROM Order_Items") or 0
        ),
        "dw_fact_sales": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Fact_Sales") or 0
        ),
        "dw_dim_date": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Dim_Date") or 0
        ),
        "dw_dim_customer_current": int(
            db_manager.fetch_scalar(
                "olap", "SELECT COUNT(*) FROM Dim_Customer WHERE is_current = 1 AND customer_id <> -1"
            )
            or 0
        ),
        "dw_dim_product": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Dim_Product WHERE product_id <> -1")
            or 0
        ),
        "dw_dim_store": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Dim_Store WHERE store_id <> -1")
            or 0
        ),
        "negative_discounts_in_dw": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Fact_Sales WHERE discount_amount < 0")
            or 0
        ),
        "negative_revenue_in_dw": int(
            db_manager.fetch_scalar("olap", "SELECT COUNT(*) FROM Fact_Sales WHERE total_revenue < 0")
            or 0
        ),
    }

    logger.info("Warehouse Integrity Validation Results: %s", checks)
    if checks["negative_discounts_in_dw"] > 0 or checks["negative_revenue_in_dw"] > 0:
        raise ETLException(
            f"Warehouse integrity check failed: negative financial metrics detected ({checks})."
        )
    return checks


def run_pipeline(env_file: str | None = None) -> int:
    """Execute the full NovaMart ETL pipeline and return process exit code."""
    log_path = configure_logging()
    logger = logging.getLogger("novamart.pipeline")
    logger.info("=== NovaMart ETL Pipeline Run Started (log=%s) ===", log_path.name)

    pipeline_start = time.perf_counter()
    db_manager: DatabaseManager | None = None
    job_metrics: list[ETLMetrics] = []

    try:
        db_manager = DatabaseManager(env_file=env_file)
        db_manager.initialize_pools()

        # Verify schemas before extraction/loading
        db_manager.verify_tables("oltp", REQUIRED_OLTP_TABLES)
        db_manager.verify_tables("olap", REQUIRED_OLAP_TABLES)

        # 1. Populate Calendar Dimension first
        date_etl = DateDimensionETL(db_manager, start_date="2024-01-01", end_date="2026-12-31")
        job_metrics.append(date_etl.run())

        # 2. Load Independent & Product Dimensions
        store_etl = StoreETL(db_manager)
        job_metrics.append(store_etl.run())

        product_etl = ProductETL(db_manager)
        job_metrics.append(product_etl.run())

        # 3. Load Customer Dimension (deduplication + SCD Type 2)
        customer_etl = CustomerETL(db_manager)
        job_metrics.append(customer_etl.run())

        # 4. Load Fact_Sales using duplicate customer alias map
        sales_etl = SalesETL(
            db_manager,
            customer_alias_map=customer_etl.duplicate_id_map,
        )
        job_metrics.append(sales_etl.run())

        # 5. Validate Warehouse Integrity
        validate_warehouse_integrity(db_manager, logger)

        total_duration = time.perf_counter() - pipeline_start
        logger.info("=== Pipeline Execution Summary (total_duration=%.4fs) ===", total_duration)
        for m in job_metrics:
            logger.info("Job Summary: %s", m.to_dict())
        logger.info("=== NovaMart ETL Pipeline Completed Successfully ===")
        return 0

    except ETLException as exc:
        total_duration = time.perf_counter() - pipeline_start
        logger.error("Pipeline failed after %.4fs: %s", total_duration, exc)
        return 1
    except Exception as exc:
        total_duration = time.perf_counter() - pipeline_start
        logger.exception("Unexpected pipeline error after %.4fs: %s", total_duration, exc)
        return 1
    finally:
        if db_manager is not None:
            db_manager.close()


if __name__ == "__main__":
    sys.exit(run_pipeline())
