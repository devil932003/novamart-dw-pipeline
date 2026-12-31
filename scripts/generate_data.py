"""Synthetic Operational Data Generator for novamart_oltp.

Generates deterministic retail data adhering to NovaMart assignment specs:
  - Categories:   8   (recommended 6-10)
  - Stores:       12  (recommended 10-15; North, South, East, West; Flagship, Express, Online)
  - Products:     75  (recommended 50-100; unit price $5.00 - $1,200.00)
  - Customers:    250 base + ~3% duplicate rows (~257 total; recommended 200-300)
  - Orders:       750 (recommended 500-1,000; spanning 18 months: 2024-07-01 to 2025-12-31)
  - Order_Items:  1-5 per order (~2,250 total; recommended 1,500-3,000; qty 1-10)

Intentional Data Quality Anomalies (for Phase 3 ETL validation):
  - Missing Customers.email:                ~8%
  - Inconsistent casing & whitespace:       ~10% of Customers.full_name & Products.product_name
  - Duplicate Customers (same name/email):  ~3% (new customer_id, same name & email)
  - Negative Order_Items.discount_amount:   ~2%

Usage:
  python scripts/generate_data.py             # Insert into live MySQL novamart_oltp
  python scripts/generate_data.py --dry-run   # Generate in-memory & print stats only
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from datetime import date, timedelta
from typing import Any

from dotenv import load_dotenv
from faker import Faker

try:
    import mysql.connector
    from mysql.connector import Error as MySQLError
except ImportError:  # pragma: no cover
    mysql = None  # type: ignore[assignment]
    MySQLError = Exception  # type: ignore[assignment,misc]

# Deterministic seeds for full reproducibility
Faker.seed(42)
random.seed(42)
fake = Faker()

ORDER_START_DATE = date(2024, 7, 1)
ORDER_END_DATE = date(2025, 12, 31)  # 18 months span

CATEGORIES_SEED = [
    ("Electronics", "Technology", "Consumer electronics, audio, and smart devices"),
    ("Apparel", "Fashion", "Everyday clothing, outerwear, and seasonal wear"),
    ("Home & Kitchen", "Living", "Appliances, cookware, and home essentials"),
    ("Groceries", "Consumables", "Pantry staples, beverages, and snacks"),
    ("Sports & Outdoors", "Lifestyle", "Fitness gear, camping, and athletic equipment"),
    ("Beauty & Personal Care", "Wellness", "Skincare, grooming, and personal care items"),
    ("Books & Stationery", "Media", "Fiction, non-fiction, and office supplies"),
    ("Toys & Games", "Entertainment", "Board games, puzzles, and children's toys"),
]

REGIONS = ["North", "South", "East", "West"]
STORE_TYPES = ["Flagship", "Express", "Online"]
PRODUCT_ADJECTIVES = [
    "Classic", "Pro", "Compact", "Ultra", "Essential", "Deluxe",
    "Eco", "Smart", "Everyday", "Signature", "Portable", "Premium",
]
PRODUCT_NOUNS_BY_CATEGORY = {
    "Electronics": ["Headphones", "Speaker", "Power Bank", "Smartwatch", "Webcam", "Monitor", "Keyboard", "Router", "Tablet", "Charger"],
    "Apparel": ["Jacket", "Sneakers", "T-Shirt", "Jeans", "Hoodie", "Scarf", "Polo Shirt", "Shorts", "Sweater", "Cap"],
    "Home & Kitchen": ["Blender", "Coffee Maker", "Air Fryer", "Cookware Set", "Desk Lamp", "Vacuum", "Kettle", "Toaster", "Mug Set", "Throw Blanket"],
    "Groceries": ["Olive Oil", "Coffee Beans", "Green Tea", "Almond Butter", "Pasta Pack", "Honey Jar", "Dark Chocolate", "Granola", "Sparkling Water", "Spice Box"],
    "Sports & Outdoors": ["Yoga Mat", "Dumbbell Set", "Backpack", "Water Bottle", "Tent", "Running Belt", "Jump Rope", "Cycling Gloves", "Sleeping Bag", "Foam Roller"],
    "Beauty & Personal Care": ["Moisturizer", "Face Serum", "Shampoo", "Sunscreen", "Body Wash", "Hair Dryer", "Lip Balm", "Perfume", "Razor Kit", "Night Cream"],
    "Books & Stationery": ["Notebook", "Fountain Pen", "Planner", "Data Guide", "Sketchbook", "Desk Organizer", "Markers", "History Book", "Cookbook", "Novel"],
    "Toys & Games": ["Board Game", "Puzzle 1000pc", "Building Blocks", "Card Game", "RC Car", "Plush Toy", "Chess Set", "Art Kit", "Trivia Pack", "Action Figure"],
}


def random_date_between(start: date, end: date) -> date:
    """Return a uniformly random date between start and end (inclusive)."""
    delta_days = (end - start).days
    return start + timedelta(days=random.randint(0, delta_days))


def mess_up_text(text: str) -> str:
    """Apply inconsistent casing and surrounding whitespace."""
    variant = random.choice(["lower_pad", "upper_pad", "mixed_pad"])
    if variant == "lower_pad":
        return f"  {text.lower()}  "
    if variant == "upper_pad":
        return f" {text.upper()}   "
    return f"  {text.swapcase()} "


def generate_categories() -> list[tuple[str, str, str]]:
    """Generate 8 fixed retail categories."""
    return list(CATEGORIES_SEED)


def generate_stores(n: int = 12) -> list[tuple[str, str, str, str, str, date]]:
    """Generate 12 stores evenly distributed across 4 regions and 3 store types."""
    stores: list[tuple[str, str, str, str, str, date]] = []
    for i in range(n):
        region = REGIONS[i % len(REGIONS)]
        store_type = STORE_TYPES[i % len(STORE_TYPES)]
        city = fake.city()
        store_name = (
            f"NovaMart {region} Online Hub {i + 1}"
            if store_type == "Online"
            else f"NovaMart {city} {store_type} {i + 1}"
        )
        location = f"{city}, {fake.state_abbr()}"
        manager_name = fake.name()
        opened_date = random_date_between(date(2016, 1, 1), date(2023, 12, 31))
        stores.append((store_name, location, region, manager_name, store_type, opened_date))
    return stores


def generate_products(category_ids: list[int], n: int = 75) -> list[tuple[str, int, float, int]]:
    """Generate 75 products with ~10% casing/whitespace anomalies."""
    products: list[tuple[str, int, float, int]] = []
    for i in range(n):
        cat_idx = i % len(category_ids)
        cat_name = CATEGORIES_SEED[cat_idx][0]
        noun = random.choice(PRODUCT_NOUNS_BY_CATEGORY[cat_name])
        adj = random.choice(PRODUCT_ADJECTIVES)
        name = f"{adj} {noun} {100 + i}"

        # ~10% casing & whitespace anomaly
        if random.random() < 0.10:
            name = mess_up_text(name)

        # Realistic price range ($5.00 - $1,200.00)
        if cat_name == "Groceries":
            price = round(random.uniform(5.00, 65.00), 2)
        elif cat_name == "Electronics":
            price = round(random.uniform(29.99, 1200.00), 2)
        else:
            price = round(random.uniform(9.99, 350.00), 2)

        products.append((name, category_ids[cat_idx], price, 1))
    return products


def generate_customers(n: int = 250) -> list[tuple[str, str | None, str, str, date]]:
    """Generate base customers + ~3% duplicates, ~8% NULL emails, ~10% messy names."""
    customers: list[tuple[str, str | None, str, str, date]] = []
    eligible_for_dup: list[tuple[str, str | None, str, str, date]] = []

    for _ in range(n):
        name = fake.name()
        email: str | None = fake.unique.email()

        # ~10% casing & whitespace anomaly
        if random.random() < 0.10:
            name = mess_up_text(name)

        # ~8% missing email anomaly
        if random.random() < 0.08:
            email = None

        city = fake.city()
        tier = random.choices(["Standard", "Silver", "Gold"], weights=[0.55, 0.30, 0.15], k=1)[0]
        signup_date = random_date_between(date(2022, 1, 1), date(2024, 6, 30))
        record = (name, email, city, tier, signup_date)
        customers.append(record)
        if email is not None:
            eligible_for_dup.append(record)

    # Inject ~3% duplicate customer rows (same name & email; DB assigns a new customer_id)
    dup_count = max(1, round(n * 0.03))
    duplicates = random.sample(eligible_for_dup, k=min(dup_count, len(eligible_for_dup)))
    customers.extend(duplicates)
    return customers


def generate_orders(
    customer_ids: list[int],
    store_rows: list[tuple[int, str]],
    n: int = 750,
) -> list[tuple[int, int, date, str, str]]:
    """Generate 750 orders spanning 18 months across physical and online stores."""
    orders: list[tuple[int, int, date, str, str]] = []
    for _ in range(n):
        customer_id = random.choice(customer_ids)
        store_id, store_type = random.choice(store_rows)
        order_date = random_date_between(ORDER_START_DATE, ORDER_END_DATE)
        order_status = random.choices(
            ["Completed", "Pending", "Cancelled", "Refunded"],
            weights=[0.88, 0.05, 0.04, 0.03],
            k=1,
        )[0]
        order_channel = "Online" if store_type == "Online" else "In-Store"
        orders.append((customer_id, store_id, order_date, order_status, order_channel))
    return orders


def generate_order_items(
    order_ids: list[int],
    product_prices: list[tuple[int, float]],
) -> list[tuple[int, int, int, float, float]]:
    """Generate 1-5 line items per order with ~2% negative discount anomalies."""
    items: list[tuple[int, int, int, float, float]] = []
    for order_id in order_ids:
        num_items = random.randint(1, 5)
        for _ in range(num_items):
            product_id, unit_price = random.choice(product_prices)
            quantity = random.randint(1, 10)
            gross = quantity * unit_price

            # Most orders get 0-15% discount; ~2% receive negative discount anomaly
            if random.random() < 0.02:
                discount_amount = round(-random.uniform(1.00, min(50.00, gross * 0.20 + 1.00)), 2)
            elif random.random() < 0.45:
                discount_amount = round(gross * random.uniform(0.02, 0.15), 2)
            else:
                discount_amount = 0.00

            items.append((order_id, product_id, quantity, unit_price, discount_amount))
    return items


def compute_anomaly_summary(
    customers: list[tuple[str, str | None, str, str, date]],
    products: list[tuple[str, int, float, int]],
    order_items: list[tuple[int, int, int, float, float]],
) -> dict[str, Any]:
    """Compute exact counts and percentages of injected data quality anomalies."""
    total_cust = len(customers)
    null_emails = sum(1 for c in customers if c[1] is None)
    messy_cust_names = sum(1 for c in customers if c[0] != c[0].strip() or c[0] != c[0].title())

    seen_identities: set[tuple[str, str]] = set()
    dup_customers = 0
    for c in customers:
        if c[1] is not None:
            key = (c[0].strip().lower(), c[1].strip().lower())
            if key in seen_identities:
                dup_customers += 1
            else:
                seen_identities.add(key)

    total_prod = len(products)
    messy_prod_names = sum(1 for p in products if p[0] != p[0].strip() or p[0] != p[0].title())

    total_items = len(order_items)
    neg_discounts = sum(1 for i in order_items if i[4] < 0)

    return {
        "customers_total": total_cust,
        "customers_null_email": f"{null_emails} ({null_emails / total_cust * 100:.2f}%)",
        "customers_messy_name": f"{messy_cust_names} ({messy_cust_names / total_cust * 100:.2f}%)",
        "customers_duplicates": f"{dup_customers} ({dup_customers / total_cust * 100:.2f}%)",
        "products_total": total_prod,
        "products_messy_name": f"{messy_prod_names} ({messy_prod_names / total_prod * 100:.2f}%)",
        "order_items_total": total_items,
        "order_items_negative_discount": f"{neg_discounts} ({neg_discounts / total_items * 100:.2f}%)",
    }


def get_oltp_connection() -> Any:
    """Create a MySQL connection to novamart_oltp using .env variables."""
    if mysql is None:
        raise RuntimeError("mysql-connector-python is not installed.")
    load_dotenv(override=False)
    user = os.getenv("OLTP_DB_USER")
    password = os.getenv("OLTP_DB_PASSWORD")
    if not user or password is None:
        raise RuntimeError(
            "Missing OLTP_DB_USER or OLTP_DB_PASSWORD. Copy .env.example to .env and configure credentials."
        )
    return mysql.connector.connect(
        host=os.getenv("OLTP_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("OLTP_DB_PORT", "3306")),
        user=user,
        password=password,
        database=os.getenv("OLTP_DB_NAME", "novamart_oltp"),
        charset="utf8mb4",
        autocommit=False,
    )


def run_dry_run() -> None:
    """Generate all datasets in memory without a MySQL connection and print stats."""
    categories = generate_categories()
    stores = generate_stores(12)
    cat_ids = list(range(1, len(categories) + 1))
    products = generate_products(cat_ids, 75)
    customers = generate_customers(250)

    store_pairs = [(idx + 1, row[4]) for idx, row in enumerate(stores)]
    cust_ids = list(range(1, len(customers) + 1))
    orders = generate_orders(cust_ids, store_pairs, 750)

    order_ids = list(range(1, len(orders) + 1))
    prod_prices = [(idx + 1, row[2]) for idx, row in enumerate(products)]
    order_items = generate_order_items(order_ids, prod_prices)

    print("=== NovaMart Synthetic Data Dry-Run ===")
    print(f"Categories : {len(categories)}")
    print(f"Stores     : {len(stores)}")
    print(f"Products   : {len(products)}")
    print(f"Customers  : {len(customers)}")
    print(f"Orders     : {len(orders)} ({ORDER_START_DATE} to {ORDER_END_DATE})")
    print(f"Order_Items: {len(order_items)}")
    print("\n=== Injected Anomaly Verification ===")
    for k, v in compute_anomaly_summary(customers, products, order_items).items():
        print(f"  {k}: {v}")


def run_database_load() -> None:
    """Generate and batch-insert synthetic data in strict parent-to-child order."""
    conn = None
    cursor = None
    try:
        conn = get_oltp_connection()
        cursor = conn.cursor()

        # Clear existing data in child-to-parent order for clean reproducible seeding
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        for tbl in ("Order_Items", "Orders", "Products", "Customers", "Stores", "Categories"):
            cursor.execute(f"TRUNCATE TABLE {tbl}")
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")

        # 1. Categories
        categories = generate_categories()
        cursor.executemany(
            "INSERT INTO Categories (category_name, department, description) VALUES (%s, %s, %s)",
            categories,
        )
        cursor.execute("SELECT category_id FROM Categories ORDER BY category_id")
        category_ids = [r[0] for r in cursor.fetchall()]

        # 2. Stores
        stores = generate_stores(12)
        cursor.executemany(
            """
            INSERT INTO Stores (
                store_name, store_location, region, manager_name, store_type, opened_date
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            stores,
        )
        cursor.execute("SELECT store_id, store_type FROM Stores ORDER BY store_id")
        store_rows = [(r[0], r[1]) for r in cursor.fetchall()]

        # 3. Products
        products = generate_products(category_ids, 75)
        cursor.executemany(
            "INSERT INTO Products (product_name, category_id, unit_price, is_active) VALUES (%s, %s, %s, %s)",
            products,
        )
        cursor.execute("SELECT product_id, unit_price FROM Products ORDER BY product_id")
        product_prices = [(int(r[0]), float(r[1])) for r in cursor.fetchall()]

        # 4. Customers
        customers = generate_customers(250)
        cursor.executemany(
            """
            INSERT INTO Customers (
                full_name, email, city, loyalty_tier, signup_date
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            customers,
        )
        cursor.execute("SELECT customer_id FROM Customers ORDER BY customer_id")
        customer_ids = [int(r[0]) for r in cursor.fetchall()]

        # 5. Orders
        orders = generate_orders(customer_ids, store_rows, 750)
        cursor.executemany(
            """
            INSERT INTO Orders (
                customer_id, store_id, order_date, order_status, order_channel
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            orders,
        )
        cursor.execute("SELECT order_id FROM Orders ORDER BY order_id")
        order_ids = [int(r[0]) for r in cursor.fetchall()]

        # 6. Order_Items
        order_items = generate_order_items(order_ids, product_prices)
        cursor.executemany(
            """
            INSERT INTO Order_Items (
                order_id, product_id, quantity, unit_price, discount_amount
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            order_items,
        )

        conn.commit()
        print("Synthetic data successfully committed to novamart_oltp.")

        # Row count verification queries
        print("\n=== Row Count Verification ===")
        for tbl in ("Categories", "Stores", "Products", "Customers", "Orders", "Order_Items"):
            cursor.execute(f"SELECT COUNT(*) FROM {tbl}")
            count = cursor.fetchone()[0]
            print(f"  {tbl:<12}: {count}")

        # Anomaly verification queries against live OLTP
        print("\n=== Live OLTP Anomaly Verification Queries ===")
        checks = [
            ("NULL emails", "SELECT COUNT(*) FROM Customers WHERE email IS NULL"),
            ("Negative discounts", "SELECT COUNT(*) FROM Order_Items WHERE discount_amount < 0"),
            (
                "Duplicate customer (name+email)",
                """
                SELECT COUNT(*) FROM (
                    SELECT LOWER(TRIM(full_name)), LOWER(TRIM(email))
                    FROM Customers
                    WHERE email IS NOT NULL
                    GROUP BY LOWER(TRIM(full_name)), LOWER(TRIM(email))
                    HAVING COUNT(*) > 1
                ) AS dupes
                """,
            ),
            (
                "Messy customer names (leading/trailing spaces)",
                "SELECT COUNT(*) FROM Customers WHERE full_name <> TRIM(full_name)",
            ),
            (
                "Messy product names (leading/trailing spaces)",
                "SELECT COUNT(*) FROM Products WHERE product_name <> TRIM(product_name)",
            ),
        ]
        for label, sql in checks:
            cursor.execute(sql)
            print(f"  {label}: {cursor.fetchone()[0]}")

    except MySQLError as exc:
        if conn is not None and conn.is_connected():
            conn.rollback()
        print(f"Database error during synthetic data generation: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        if conn is not None and conn.is_connected():
            conn.rollback()
        print(f"Error during synthetic data generation: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        if cursor is not None:
            cursor.close()
        if conn is not None and conn.is_connected():
            conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic data for novamart_oltp.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate data in memory and print counts/anomalies without connecting to MySQL.",
    )
    args = parser.parse_args()

    if args.dry_run:
        run_dry_run()
    else:
        run_database_load()


if __name__ == "__main__":
    main()
