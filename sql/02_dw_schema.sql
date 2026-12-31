-- =============================================================================
-- NovaMart OLAP Data Warehouse Schema (Star Schema)
-- Database: novamart_dw
-- File: sql/02_dw_schema.sql
-- Description:
--   Creates the dimensional Star Schema optimized for analytical querying.
--   Implements SCD Type 2 on Dim_Customer to preserve historical changes to
--   customer city (address) and loyalty_tier over time.
--   Uses integer surrogate keys on all dimensions and Fact_Sales, with
--   YYYYMMDD integer format for Dim_Date.date_key.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS novamart_dw
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE novamart_dw;

-- Drop tables in child-to-parent order for clean re-initialization
SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS Fact_Sales;
DROP TABLE IF EXISTS Dim_Customer;
DROP TABLE IF EXISTS Dim_Product;
DROP TABLE IF EXISTS Dim_Store;
DROP TABLE IF EXISTS Dim_Date;
SET FOREIGN_KEY_CHECKS = 1;

-- -----------------------------------------------------------------------------
-- 1. Dim_Date (Calendar Dimension)
-- Pre-populated with every calendar day covering order history (2024-01-01 to
-- 2026-12-31) plus an unknown date member (date_key = 19000101).
-- -----------------------------------------------------------------------------
CREATE TABLE Dim_Date (
    date_key        INT             NOT NULL,
    full_date       DATE            NOT NULL,
    day             TINYINT         NOT NULL,
    month           TINYINT         NOT NULL,
    month_name      VARCHAR(15)     NOT NULL,
    quarter         TINYINT         NOT NULL,
    year            SMALLINT        NOT NULL,
    day_of_week     TINYINT         NOT NULL,
    day_name        VARCHAR(15)     NOT NULL,
    is_weekend      TINYINT(1)      NOT NULL,
    CONSTRAINT pk_dim_date PRIMARY KEY (date_key),
    CONSTRAINT uq_dim_date_full_date UNIQUE (full_date),
    CONSTRAINT chk_dim_date_day CHECK (day BETWEEN 1 AND 31),
    CONSTRAINT chk_dim_date_month CHECK (month BETWEEN 1 AND 12),
    CONSTRAINT chk_dim_date_quarter CHECK (quarter BETWEEN 1 AND 4),
    CONSTRAINT chk_dim_date_weekend CHECK (is_weekend IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- -----------------------------------------------------------------------------
-- 2. Dim_Customer (SCD Type 2)
-- Tracks customer city and loyalty_tier history using effective_from,
-- effective_to, and is_current flags.
-- -----------------------------------------------------------------------------
CREATE TABLE Dim_Customer (
    customer_key        INT             NOT NULL AUTO_INCREMENT,
    customer_id         INT             NOT NULL,
    full_name           VARCHAR(150)    NOT NULL,
    email               VARCHAR(150)    NOT NULL,
    city                VARCHAR(100)    NOT NULL,
    loyalty_tier        VARCHAR(30)     NOT NULL,
    signup_date         DATE            NULL,
    is_email_missing    TINYINT(1)      NOT NULL DEFAULT 0,
    effective_from      DATE            NOT NULL,
    effective_to        DATE            NOT NULL DEFAULT '9999-12-31',
    is_current          TINYINT(1)      NOT NULL DEFAULT 1,
    CONSTRAINT pk_dim_customer PRIMARY KEY (customer_key),
    CONSTRAINT chk_dim_customer_current CHECK (is_current IN (0, 1)),
    CONSTRAINT chk_dim_customer_email_missing CHECK (is_email_missing IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_dim_customer_nat_current ON Dim_Customer (customer_id, is_current);
CREATE INDEX idx_dim_customer_email ON Dim_Customer (email);

-- -----------------------------------------------------------------------------
-- 3. Dim_Product (Denormalized Product + Category Hierarchy)
-- Integrates category_name and department directly into the dimension table
-- to eliminate joins in analytical queries (pure Star Schema).
-- -----------------------------------------------------------------------------
CREATE TABLE Dim_Product (
    product_key     INT             NOT NULL AUTO_INCREMENT,
    product_id      INT             NOT NULL,
    product_name    VARCHAR(150)    NOT NULL,
    category_id     INT             NOT NULL,
    category_name   VARCHAR(100)    NOT NULL,
    department      VARCHAR(100)    NOT NULL,
    unit_price      DECIMAL(10, 2)  NOT NULL,
    is_active       TINYINT(1)      NOT NULL DEFAULT 1,
    CONSTRAINT pk_dim_product PRIMARY KEY (product_key),
    CONSTRAINT uq_dim_product_nat_key UNIQUE (product_id),
    CONSTRAINT chk_dim_product_unit_price CHECK (unit_price >= 0.00)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_dim_product_category_name ON Dim_Product (category_name);
CREATE INDEX idx_dim_product_department ON Dim_Product (department);

-- -----------------------------------------------------------------------------
-- 4. Dim_Store
-- Contains store location, geographic region, manager, and store type.
-- -----------------------------------------------------------------------------
CREATE TABLE Dim_Store (
    store_key       INT             NOT NULL AUTO_INCREMENT,
    store_id        INT             NOT NULL,
    store_name      VARCHAR(120)    NOT NULL,
    store_location  VARCHAR(150)    NOT NULL,
    region          VARCHAR(30)     NOT NULL,
    manager_name    VARCHAR(100)    NOT NULL,
    store_type      VARCHAR(30)     NOT NULL,
    opened_date     DATE            NULL,
    CONSTRAINT pk_dim_store PRIMARY KEY (store_key),
    CONSTRAINT uq_dim_store_nat_key UNIQUE (store_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_dim_store_region ON Dim_Store (region);
CREATE INDEX idx_dim_store_type ON Dim_Store (store_type);

-- -----------------------------------------------------------------------------
-- 5. Fact_Sales
-- Grain: One row per order line item (Order_Items.order_item_id).
-- order_id is stored as a degenerate dimension for accurate distinct order
-- counts and Average Order Value (AOV) calculations.
-- order_item_id is UNIQUE to guarantee idempotent ETL reruns without creating
-- duplicate fact records.
-- -----------------------------------------------------------------------------
CREATE TABLE Fact_Sales (
    sales_key       BIGINT          NOT NULL AUTO_INCREMENT,
    order_item_id   INT             NOT NULL,
    order_id        INT             NOT NULL,
    date_key        INT             NOT NULL,
    customer_key    INT             NOT NULL,
    product_key     INT             NOT NULL,
    store_key       INT             NOT NULL,
    order_channel   VARCHAR(20)     NOT NULL,
    quantity_sold   INT             NOT NULL,
    unit_price      DECIMAL(10, 2)  NOT NULL,
    discount_amount DECIMAL(10, 2)  NOT NULL DEFAULT 0.00,
    total_revenue   DECIMAL(12, 2)  NOT NULL,
    loaded_at       TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_fact_sales PRIMARY KEY (sales_key),
    CONSTRAINT uq_fact_sales_order_item_id UNIQUE (order_item_id),
    CONSTRAINT fk_fact_sales_date
        FOREIGN KEY (date_key) REFERENCES Dim_Date (date_key)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT fk_fact_sales_customer
        FOREIGN KEY (customer_key) REFERENCES Dim_Customer (customer_key)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT fk_fact_sales_product
        FOREIGN KEY (product_key) REFERENCES Dim_Product (product_key)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT fk_fact_sales_store
        FOREIGN KEY (store_key) REFERENCES Dim_Store (store_key)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT chk_fact_sales_qty CHECK (quantity_sold > 0),
    CONSTRAINT chk_fact_sales_unit_price CHECK (unit_price >= 0.00),
    CONSTRAINT chk_fact_sales_discount CHECK (discount_amount >= 0.00),
    CONSTRAINT chk_fact_sales_revenue CHECK (total_revenue >= 0.00)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Foreign key & analytical query indexes on Fact_Sales
CREATE INDEX idx_fact_sales_date_key ON Fact_Sales (date_key);
CREATE INDEX idx_fact_sales_customer_key ON Fact_Sales (customer_key);
CREATE INDEX idx_fact_sales_product_key ON Fact_Sales (product_key);
CREATE INDEX idx_fact_sales_store_key ON Fact_Sales (store_key);
CREATE INDEX idx_fact_sales_order_id ON Fact_Sales (order_id);

-- -----------------------------------------------------------------------------
-- Seed Unknown Dimension Members
-- Ensures Fact_Sales can safely reference valid surrogate keys if any source
-- natural key is ever missing or unmatched during ETL processing.
-- -----------------------------------------------------------------------------
INSERT INTO Dim_Date (
    date_key, full_date, day, month, month_name, quarter, year,
    day_of_week, day_name, is_weekend
) VALUES (
    19000101, '1900-01-01', 1, 1, 'January', 1, 1900,
    1, 'Monday', 0
);

INSERT INTO Dim_Customer (
    customer_key, customer_id, full_name, email, city, loyalty_tier,
    signup_date, is_email_missing, effective_from, effective_to, is_current
) VALUES (
    -1, -1, 'Unknown Customer', 'unknown@novamart.local', 'Unknown', 'Standard',
    NULL, 1, '1900-01-01', '9999-12-31', 1
);

INSERT INTO Dim_Product (
    product_key, product_id, product_name, category_id, category_name,
    department, unit_price, is_active
) VALUES (
    -1, -1, 'Unknown Product', -1, 'Unknown',
    'Unknown', 0.00, 0
);

INSERT INTO Dim_Store (
    store_key, store_id, store_name, store_location, region,
    manager_name, store_type, opened_date
) VALUES (
    -1, -1, 'Unknown Store', 'Unknown', 'Unknown',
    'Unknown', 'Unknown', NULL
);
