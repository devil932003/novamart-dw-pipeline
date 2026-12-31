-- =============================================================================
-- NovaMart OLTP Database Schema (3NF)
-- Database: novamart_oltp
-- File: sql/01_oltp_schema.sql
-- Description:
--   Creates the normalized Third Normal Form (3NF) operational database
--   supporting NovaMart's physical store and online retail transactions.
--
-- Design Note on Intentional Data Quality Anomalies (per assignment Sec 3.3):
--   To allow controlled synthetic anomalies to enter the OLTP layer and be
--   validated/cleansed by the Phase 3 Python ETL pipeline:
--     1. Customers.email is nullable (NULL allowed for ~8% missing emails) and
--        intentionally omits a UNIQUE constraint so ~3% duplicate customer
--        records (same name & email, different customer_id) can be loaded.
--     2. Order_Items.discount_amount intentionally omits a CHECK (>= 0)
--        constraint so ~2% negative discounts can reach the ETL layer.
--   All other primary keys, foreign keys, NOT NULL, UNIQUE, and CHECK
--   constraints are strictly enforced to maintain referential integrity.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS novamart_oltp
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE novamart_oltp;

-- Drop tables in child-to-parent order for clean re-initialization
SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS Order_Items;
DROP TABLE IF EXISTS Orders;
DROP TABLE IF EXISTS Products;
DROP TABLE IF EXISTS Customers;
DROP TABLE IF EXISTS Stores;
DROP TABLE IF EXISTS Categories;
SET FOREIGN_KEY_CHECKS = 1;

-- -----------------------------------------------------------------------------
-- 1. Categories
-- Lookup table for product categories and top-level department hierarchy.
-- -----------------------------------------------------------------------------
CREATE TABLE Categories (
    category_id     INT             NOT NULL AUTO_INCREMENT,
    category_name   VARCHAR(100)    NOT NULL,
    department      VARCHAR(100)    NOT NULL,
    description     VARCHAR(255)    NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_categories PRIMARY KEY (category_id),
    CONSTRAINT uq_categories_name UNIQUE (category_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- -----------------------------------------------------------------------------
-- 2. Stores
-- Represents both physical retail stores (Flagship, Express) and Online channel.
-- -----------------------------------------------------------------------------
CREATE TABLE Stores (
    store_id        INT             NOT NULL AUTO_INCREMENT,
    store_name      VARCHAR(120)    NOT NULL,
    store_location  VARCHAR(150)    NOT NULL,
    region          ENUM('North', 'South', 'East', 'West') NOT NULL,
    manager_name    VARCHAR(100)    NOT NULL,
    store_type      ENUM('Flagship', 'Express', 'Online')  NOT NULL,
    opened_date     DATE            NOT NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_stores PRIMARY KEY (store_id),
    CONSTRAINT uq_stores_name UNIQUE (store_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- -----------------------------------------------------------------------------
-- 3. Products
-- Product catalog referencing Categories (N:1).
-- -----------------------------------------------------------------------------
CREATE TABLE Products (
    product_id      INT             NOT NULL AUTO_INCREMENT,
    product_name    VARCHAR(150)    NOT NULL,
    category_id     INT             NOT NULL,
    unit_price      DECIMAL(10, 2)  NOT NULL,
    is_active       TINYINT(1)      NOT NULL DEFAULT 1,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_products PRIMARY KEY (product_id),
    CONSTRAINT fk_products_category
        FOREIGN KEY (category_id) REFERENCES Categories (category_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT chk_products_unit_price CHECK (unit_price >= 0.00)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_products_category_id ON Products (category_id);

-- -----------------------------------------------------------------------------
-- 4. Customers
-- Customer master data. email is nullable and non-unique by design to permit
-- controlled anomaly injection (~8% NULL email, ~3% duplicate customer rows).
-- -----------------------------------------------------------------------------
CREATE TABLE Customers (
    customer_id     INT             NOT NULL AUTO_INCREMENT,
    full_name       VARCHAR(150)    NOT NULL,
    email           VARCHAR(150)    NULL,
    city            VARCHAR(100)    NOT NULL,
    loyalty_tier    ENUM('Standard', 'Silver', 'Gold') NOT NULL DEFAULT 'Standard',
    signup_date     DATE            NOT NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_customers PRIMARY KEY (customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_customers_email ON Customers (email);

-- -----------------------------------------------------------------------------
-- 5. Orders
-- Order header referencing Customers (N:1) and Stores (N:1).
-- -----------------------------------------------------------------------------
CREATE TABLE Orders (
    order_id        INT             NOT NULL AUTO_INCREMENT,
    customer_id     INT             NOT NULL,
    store_id        INT             NOT NULL,
    order_date      DATE            NOT NULL,
    order_status    ENUM('Completed', 'Pending', 'Cancelled', 'Refunded') NOT NULL DEFAULT 'Completed',
    order_channel   ENUM('In-Store', 'Online') NOT NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_orders PRIMARY KEY (order_id),
    CONSTRAINT fk_orders_customer
        FOREIGN KEY (customer_id) REFERENCES Customers (customer_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT fk_orders_store
        FOREIGN KEY (store_id) REFERENCES Stores (store_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_orders_customer_id ON Orders (customer_id);
CREATE INDEX idx_orders_store_id ON Orders (store_id);
CREATE INDEX idx_orders_order_date ON Orders (order_date);

-- -----------------------------------------------------------------------------
-- 6. Order_Items
-- Junction / line-item table resolving the M:N relationship between Orders
-- and Products. discount_amount omits CHECK (>= 0) to allow ~2% negative
-- discount anomaly injection for ETL validation.
-- -----------------------------------------------------------------------------
CREATE TABLE Order_Items (
    order_item_id   INT             NOT NULL AUTO_INCREMENT,
    order_id        INT             NOT NULL,
    product_id      INT             NOT NULL,
    quantity        INT             NOT NULL,
    unit_price      DECIMAL(10, 2)  NOT NULL,
    discount_amount DECIMAL(10, 2)  NOT NULL DEFAULT 0.00,
    CONSTRAINT pk_order_items PRIMARY KEY (order_item_id),
    CONSTRAINT fk_order_items_order
        FOREIGN KEY (order_id) REFERENCES Orders (order_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT fk_order_items_product
        FOREIGN KEY (product_id) REFERENCES Products (product_id)
        ON UPDATE CASCADE
        ON DELETE RESTRICT,
    CONSTRAINT chk_order_items_quantity CHECK (quantity > 0),
    CONSTRAINT chk_order_items_unit_price CHECK (unit_price >= 0.00)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE INDEX idx_order_items_order_id ON Order_Items (order_id);
CREATE INDEX idx_order_items_product_id ON Order_Items (product_id);
