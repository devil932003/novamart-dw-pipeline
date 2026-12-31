# NovaMart Retail Sales & Inventory Data Warehouse Pipeline

An end-to-end **Operational-to-Analytical Data Pipeline** for NovaMart, a mid-sized multi-channel retail chain. This project implements a normalized 3NF operational database (`novamart_oltp`), deterministic synthetic data generation with controlled data-quality anomalies, a dimensional Star Schema data warehouse (`novamart_dw`) with SCD Type 2 history tracking, a modular Object-Oriented Python ETL pipeline, and MySQL 8.0+ analytical SQL reporting.

---

## 1. Business Problem & Objectives

NovaMart runs daily physical-store and online transactions in a transactional database. Running heavy historical trend analysis, regional product rankings, or customer segmentation directly on the live operational system risks slowing down store operations.

**Objectives:**
1. Model a normalized **3NF OLTP schema** (`novamart_oltp`) capturing Customers, Products, Categories, Stores, Orders, and Order_Items.
2. Generate realistic, deterministic synthetic retail data spanning 18 months with controlled data-quality anomalies.
3. Model a **Star Schema OLAP warehouse** (`novamart_dw`) optimized for fast analytical reads.
4. Build a **modular Python OOP ETL pipeline** (`BaseETL`, `DatabaseManager`, concrete dimension & fact ETL classes) to extract, cleanse, deduplicate, apply SCD Type 2, and load data idempotently.
5. Answer four core executive BI questions in SQL using CTEs, `LAG()`, `DENSE_RANK()`, and conditional `CASE` aggregation.

---

## 2. Technologies Used

- **Python 3.11+** (Object-Oriented Programming, `abc`, `logging`, `dataclasses`)
- **MySQL 8.0+ & MySQL Workbench** (DDL, CTEs, Window Functions, EER & Star Schema modeling)
- **Libraries:** `mysql-connector-python`, `pandas`, `Faker`, `python-dotenv`, `matplotlib` (for reproducible DDL-derived diagrams)
- **Version Control:** Git & GitHub (protected `main`, `develop` integration, feature branches, PR workflow)

---

## 3. Architecture Overview

```text
novamart_oltp (3NF)  -->  Python OOP ETL Pipeline (src/)  -->  novamart_dw (Star Schema)  -->  SQL Analytics
   Categories                 DateDimensionETL                      Dim_Date                    MoM Revenue Growth
   Stores                     StoreETL                              Dim_Store                   Top Regional Performers
   Products                   ProductETL (denormalized)             Dim_Product                 Customer Segmentation
   Customers (messy)          CustomerETL (clean + dedupe + SCD2)   Dim_Customer (SCD2)         Weekend vs Weekday
   Orders + Order_Items       SalesETL (clean + SK map + revenue)   Fact_Sales
```

---

## 4. OLTP Database Design (`novamart_oltp`)

Defined in `sql/01_oltp_schema.sql` with 6 normalized tables supporting both **In-Store** (`Flagship`, `Express`) and **Online** channels:

| Table | Purpose | Key Relationships |
|---|---|---|
| `Categories` | Product category & department lookup | 1:N to `Products` |
| `Stores` | Physical & online store metadata | 1:N to `Orders` |
| `Products` | Product catalog & list price | N:1 to `Categories`, 1:N to `Order_Items` |
| `Customers` | Customer master data | 1:N to `Orders` |
| `Orders` | Order header (date, status, channel) | N:1 to `Customers`, N:1 to `Stores`, 1:N to `Order_Items` |
| `Order_Items` | Line items resolving Orders M:N Products | N:1 to `Orders`, N:1 to `Products` |

**Intentional Anomaly Allowances (per Assignment Section 3.3):**
- `Customers.email` is nullable (`NULL`) and omits a `UNIQUE` constraint so `~8%` missing emails and `~3%` duplicate customer records can enter `novamart_oltp` and be handled by `CustomerETL`.
- `Order_Items.discount_amount` omits `CHECK (discount_amount >= 0)` so `~2%` negative discounts can enter `novamart_oltp` and be handled by `SalesETL`.

![NovaMart OLTP EER Diagram](docs/oltp_eer_diagram.png)

*(Diagram generated reproducibly from `sql/01_oltp_schema.sql` using `scripts/generate_diagrams.py` via Python/matplotlib.)*

---

## 5. OLAP Star Schema Design (`novamart_dw`)

Defined in `sql/02_dw_schema.sql`:

- **`Fact_Sales`** (grain: one row per order line item `order_item_id`)
  - Surrogate PK: `sales_key`
  - Unique natural key: `order_item_id` (enforces idempotent ETL reruns)
  - Degenerate dimension: `order_id` (for accurate `COUNT(DISTINCT order_id)` and AOV)
  - Foreign keys (all indexed): `date_key`, `customer_key`, `product_key`, `store_key`
  - Measures: `quantity_sold`, `unit_price`, `discount_amount`, `total_revenue`
- **`Dim_Date`**: Integer `date_key` (`YYYYMMDD`), `full_date`, `day`, `month`, `month_name`, `quarter`, `year`, `day_of_week`, `day_name`, `is_weekend`. Populated for `2024-01-01` through `2026-12-31`.
- **`Dim_Customer` (SCD Type 2)**: Surrogate `customer_key`, natural `customer_id`, cleansed `full_name`, `email`, `is_email_missing`, tracked `city` and `loyalty_tier`, plus `effective_from`, `effective_to`, and `is_current`.
- **`Dim_Product`**: Denormalized product attributes integrated with `category_name` and `department`.
- **`Dim_Store`**: `store_name`, `store_location`, `region`, `manager_name`, `store_type`, `opened_date`.
- **Unknown Members**: Seeded with surrogate key `-1` (`19000101` for `Dim_Date`) so missing/unmatched references never break fact-table referential integrity.

**Why SCD Type 2 for `Dim_Customer`?**
Tracking changes to customer `city` (location/address) and `loyalty_tier` with `effective_from`/`effective_to`/`is_current` preserves historical point-in-time accuracy. When a customer moves or upgrades tiers, past sales remain tied to their historical attributes while new sales link to the current record.

![NovaMart OLAP Star Schema Diagram](docs/dw_star_schema.png)

*(Diagram generated reproducibly from `sql/02_dw_schema.sql` using `scripts/generate_diagrams.py` via Python/matplotlib.)*

---

## 6. Python OOP ETL Pipeline (`src/`)

- **`db_manager.py`**: Encapsulates credentials from environment variables (`python-dotenv`), manages separate OLTP and OLAP `MySQLConnectionPool` instances, provides transactional context managers (`commit`/`rollback`), defines custom exceptions (`ETLException`, `DatabaseConnectionError`, `TransformationError`, `DataLoadError`), and prevents credentials from leaking into logs.
- **`base_etl.py`**: Abstract base class `BaseETL(ABC)` requiring `extract()`, `transform()`, and `load()`, plus shared `run()` execution and structured `ETLMetrics`.
- **`dimension_etl.py`**:
  - `DateDimensionETL`: Pre-populates `Dim_Date`.
  - `StoreETL`: Cleans whitespace/casing and upserts `Dim_Store`.
  - `ProductETL`: Denormalizes `Products` + `Categories`, cleans `product_name`, and upserts `Dim_Product`.
  - `CustomerETL`: Imputes missing emails (`unknown@novamart.local`, `is_email_missing=1`), normalizes casing/whitespace, deduplicates identical `(full_name, email)` rows (keeping earliest `customer_id` and building `duplicate_id_map`), and applies **SCD Type 2**.
- **`fact_etl.py`**: `SalesETL` extracts `Orders` + `Order_Items`, resolves duplicate `customer_id`s via `duplicate_id_map`, converts negative discounts to `0.00`, caps discounts at gross amount, calculates `total_revenue`, maps natural keys to surrogate keys (with `-1` / `19000101` fallbacks), and loads `Fact_Sales` idempotently via `ON DUPLICATE KEY UPDATE`.
- **`main.py`**: Orchestrates logging to `logs/novamart_etl.log`, schema verification, dependency-ordered loading, post-load warehouse integrity checks, and safe cleanup.

**Transaction Strategy Note:** Each ETL job commits its target table load independently inside a `DatabaseManager.transaction()` block. Rerunning the pipeline is idempotent (no duplicate dimension or fact rows), though the full multi-table run is not a single distributed atomic transaction.

---

## 7. Analytical SQL Reporting (`sql/03_analytics_queries.sql`)

1. **Monthly Revenue Growth**: Uses `LAG()` over chronologically ordered monthly aggregates, safely handling the first month and zero prior-month revenue (`NULLIF`).
2. **Top Regional Performers**: Uses CTEs and `DENSE_RANK() OVER (PARTITION BY region, category_name ORDER BY total_revenue DESC, total_units_sold DESC)` filtered to rank `<= 3`.
3. **Customer Segmentation**: Aggregates lifetime spend across SCD Type 2 versions per `customer_id` and classifies active customers using documented thresholds:
   - **Gold:** `total_lifetime_spend >= 5000.00`
   - **Silver:** `total_lifetime_spend >= 2000.00 AND < 5000.00`
   - **Bronze:** `total_lifetime_spend < 2000.00`
   *(Thresholds are documented assumptions because the assignment did not specify numeric cutoffs.)*
4. **Weekend vs. Weekday Performance**: Joins `Fact_Sales` with `Dim_Date` and computes distinct order volume (`COUNT(DISTINCT order_id)`), total units sold, Average Order Value (`total_revenue / COUNT(DISTINCT order_id)`), and daily averages.

---

## 8. Repository Structure

```text
novamart-dw-pipeline/
├── docs/
│   ├── oltp_eer_diagram.png
│   └── dw_star_schema.png
├── scripts/
│   ├── generate_data.py
│   └── generate_diagrams.py
├── sql/
│   ├── 01_oltp_schema.sql
│   ├── 02_dw_schema.sql
│   └── 03_analytics_queries.sql
├── src/
│   ├── __init__.py
│   ├── db_manager.py
│   ├── base_etl.py
│   ├── dimension_etl.py
│   ├── fact_etl.py
│   └── main.py
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## 9. Local Setup & Execution Instructions (Windows / VS Code)

### Step 1: Clone & Create Virtual Environment
```powershell
git clone https://github.com/devil932003/novamart-dw-pipeline.git
cd novamart-dw-pipeline
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Step 2: Configure Environment Variables
```powershell
Copy-Item .env.example .env
```
Edit `.env` and fill in your local MySQL credentials (`OLTP_DB_USER`, `OLTP_DB_PASSWORD`, `OLAP_DB_USER`, `OLAP_DB_PASSWORD`).

### Step 3: Initialize Databases in MySQL Workbench (or MySQL CLI)
Run both DDL scripts in order:
```powershell
mysql -u root -p < sql/01_oltp_schema.sql
mysql -u root -p < sql/02_dw_schema.sql
```

### Step 4: Generate Synthetic Operational Data
```powershell
python scripts/generate_data.py
```
*(Optional preview without a database: `python scripts/generate_data.py --dry-run`)*

### Step 5: Run the ETL Pipeline
```powershell
python src/main.py
```
Inspect execution metrics and data-quality handling in `logs/novamart_etl.log`.

### Step 6: Run Analytical SQL Queries
Open `sql/03_analytics_queries.sql` in **MySQL Workbench** and execute all queries against `novamart_dw`, or run:
```powershell
mysql -u root -p novamart_dw < sql/03_analytics_queries.sql
```

### Step 7: Regenerate Diagrams (Optional)
```powershell
python scripts/generate_diagrams.py
```

---

## 10. Git & GitHub Workflow

Recommended branch setup (not automatically executed on a remote repo):
```bash
git init
git checkout -b main
git add .
git commit -m "chore: initial project structure"
git checkout -b develop
git checkout -b feature/er-modeling
# After completing changes:
git push -u origin feature/er-modeling
# Open a Pull Request into develop, review/approve, then merge develop -> main via PR.
```

---

## 11. Known Limitations

- The assignment's MySQL Workbench EER/Star Schema export requirement is fulfilled in headless environments via a reproducible DDL-parsing script (`scripts/generate_diagrams.py` using `matplotlib`). You can also reverse-engineer `sql/01_oltp_schema.sql` and `sql/02_dw_schema.sql` inside MySQL Workbench if a native Workbench `.mwb` export is required by your instructor.
- This repository does not include a live MySQL execution log (`logs/novamart_etl.log`) until you execute `src/main.py` against your local MySQL 8.0+ server.
