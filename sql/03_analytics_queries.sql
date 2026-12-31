-- =============================================================================
-- NovaMart Analytical SQL Reporting Queries
-- Database: novamart_dw (Star Schema)
-- File: sql/03_analytics_queries.sql
-- Compatibility: MySQL 8.0+ (uses CTEs and Window Functions)
-- =============================================================================

USE novamart_dw;

-- =============================================================================
-- Query 1: Monthly Revenue Growth (Month-over-Month %)
-- Business Question:
--   Calculate the Month-over-Month (MoM) revenue growth percentage across
--   all stores using SQL Window Functions (LAG()).
-- Logic:
--   1. Aggregate total_revenue, distinct order_count, and total_units by
--      calendar year and month (excluding the unknown date sentinel 19000101).
--   2. Use LAG(monthly_revenue) ordered chronologically to retrieve the prior
--      month's revenue.
--   3. Safely handle the first month (NULL previous revenue) and zero previous
--      revenue (NULLIF) to prevent division-by-zero errors.
-- =============================================================================
WITH monthly_sales AS (
    SELECT
        d.year,
        d.month,
        d.month_name,
        COUNT(DISTINCT fs.order_id) AS total_orders,
        SUM(fs.quantity_sold)       AS total_units_sold,
        ROUND(SUM(fs.total_revenue), 2) AS monthly_revenue
    FROM Fact_Sales AS fs
    INNER JOIN Dim_Date AS d
        ON fs.date_key = d.date_key
    WHERE d.date_key <> 19000101
    GROUP BY
        d.year,
        d.month,
        d.month_name
),
monthly_with_lag AS (
    SELECT
        year,
        month,
        month_name,
        total_orders,
        total_units_sold,
        monthly_revenue,
        LAG(monthly_revenue) OVER (ORDER BY year, month) AS prev_month_revenue
    FROM monthly_sales
)
SELECT
    year,
    month,
    month_name,
    total_orders,
    total_units_sold,
    monthly_revenue,
    prev_month_revenue,
    ROUND(monthly_revenue - prev_month_revenue, 2) AS revenue_change_abs,
    CASE
        WHEN prev_month_revenue IS NULL THEN NULL
        WHEN prev_month_revenue = 0 THEN NULL
        ELSE ROUND(
            ((monthly_revenue - prev_month_revenue) / NULLIF(prev_month_revenue, 0)) * 100.0,
            2
        )
    END AS mom_growth_pct
FROM monthly_with_lag
ORDER BY year, month;


-- =============================================================================
-- Query 2: Top Regional Performers
-- Business Question:
--   Identify the top 3 best-selling products per category within each
--   geographic region using Common Table Expressions (CTEs) and DENSE_RANK().
-- Logic:
--   1. Join Fact_Sales with Dim_Store and Dim_Product (excluding unknown
--      members with surrogate key -1).
--   2. Aggregate total_units_sold and total_revenue per (region, category_name,
--      product_id, product_name).
--   3. Rank products within each (region, category_name) partition by
--      total_revenue DESC (tie-breaking on total_units_sold DESC) using
--      DENSE_RANK().
--   4. Filter to rank <= 3.
-- =============================================================================
WITH regional_product_sales AS (
    SELECT
        s.region,
        p.category_name,
        p.product_id,
        p.product_name,
        SUM(fs.quantity_sold)           AS total_units_sold,
        ROUND(SUM(fs.total_revenue), 2) AS total_revenue
    FROM Fact_Sales AS fs
    INNER JOIN Dim_Store AS s
        ON fs.store_key = s.store_key
    INNER JOIN Dim_Product AS p
        ON fs.product_key = p.product_key
    WHERE s.store_key <> -1
      AND p.product_key <> -1
    GROUP BY
        s.region,
        p.category_name,
        p.product_id,
        p.product_name
),
ranked_products AS (
    SELECT
        region,
        category_name,
        product_id,
        product_name,
        total_units_sold,
        total_revenue,
        DENSE_RANK() OVER (
            PARTITION BY region, category_name
            ORDER BY total_revenue DESC, total_units_sold DESC
        ) AS regional_category_rank
    FROM regional_product_sales
)
SELECT
    region,
    category_name,
    regional_category_rank,
    product_id,
    product_name,
    total_units_sold,
    total_revenue
FROM ranked_products
WHERE regional_category_rank <= 3
ORDER BY
    region,
    category_name,
    regional_category_rank,
    total_revenue DESC;


-- =============================================================================
-- Query 3: Customer Segmentation (Gold / Silver / Bronze)
-- Business Question:
--   Categorize active customers into spending tiers (Gold, Silver, Bronze)
--   based on their total lifetime spend using conditional aggregation and
--   CASE statements.
--
-- Documented Tier Thresholds (assignment does not prescribe numeric cutoffs;
-- chosen to produce meaningful retail distribution on the synthetic dataset):
--   - Gold:   total_lifetime_spend >= 5000.00
--   - Silver: total_lifetime_spend >= 2000.00 AND < 5000.00
--   - Bronze: total_lifetime_spend <  2000.00
--
-- Note on SCD Type 2:
--   Fact_Sales rows may point to historical customer_key versions of the same
--   natural customer_id. Grouping by c.customer_id ensures a customer's full
--   lifetime spend is aggregated accurately across SCD Type 2 versions.
-- =============================================================================
WITH customer_lifetime_spend AS (
    SELECT
        c.customer_id,
        MAX(CASE WHEN c.is_current = 1 THEN c.full_name END)    AS full_name,
        MAX(CASE WHEN c.is_current = 1 THEN c.email END)        AS email,
        MAX(CASE WHEN c.is_current = 1 THEN c.city END)         AS city,
        MAX(CASE WHEN c.is_current = 1 THEN c.loyalty_tier END) AS olap_loyalty_tier,
        COUNT(DISTINCT fs.order_id)                             AS total_orders,
        SUM(fs.quantity_sold)                                   AS total_units_purchased,
        ROUND(SUM(fs.total_revenue), 2)                         AS total_lifetime_spend
    FROM Fact_Sales AS fs
    INNER JOIN Dim_Customer AS c
        ON fs.customer_key = c.customer_key
    WHERE c.customer_id <> -1
    GROUP BY c.customer_id
),
segmented_customers AS (
    SELECT
        customer_id,
        full_name,
        email,
        city,
        olap_loyalty_tier,
        total_orders,
        total_units_purchased,
        total_lifetime_spend,
        CASE
            WHEN total_lifetime_spend >= 5000.00 THEN 'Gold'
            WHEN total_lifetime_spend >= 2000.00 THEN 'Silver'
            ELSE 'Bronze'
        END AS spend_tier
    FROM customer_lifetime_spend
)
-- 3a. Tier-level summary with conditional aggregation
SELECT
    spend_tier,
    COUNT(*)                                                                AS customer_count,
    ROUND(SUM(total_lifetime_spend), 2)                                     AS tier_total_revenue,
    ROUND(AVG(total_lifetime_spend), 2)                                     AS avg_spend_per_customer,
    SUM(CASE WHEN total_orders >= 5 THEN 1 ELSE 0 END)                      AS repeat_buyers_5plus_orders,
    ROUND(
        (SUM(total_lifetime_spend) / NULLIF(SUM(SUM(total_lifetime_spend)) OVER (), 0)) * 100.0,
        2
    )                                                                       AS pct_of_total_revenue
FROM segmented_customers
GROUP BY spend_tier
ORDER BY
    CASE spend_tier
        WHEN 'Gold' THEN 1
        WHEN 'Silver' THEN 2
        ELSE 3
    END;

-- 3b. Customer-level detail listing (top spenders first)
WITH customer_lifetime_spend AS (
    SELECT
        c.customer_id,
        MAX(CASE WHEN c.is_current = 1 THEN c.full_name END)    AS full_name,
        MAX(CASE WHEN c.is_current = 1 THEN c.city END)         AS city,
        COUNT(DISTINCT fs.order_id)                             AS total_orders,
        ROUND(SUM(fs.total_revenue), 2)                         AS total_lifetime_spend
    FROM Fact_Sales AS fs
    INNER JOIN Dim_Customer AS c
        ON fs.customer_key = c.customer_key
    WHERE c.customer_id <> -1
    GROUP BY c.customer_id
)
SELECT
    customer_id,
    full_name,
    city,
    total_orders,
    total_lifetime_spend,
    CASE
        WHEN total_lifetime_spend >= 5000.00 THEN 'Gold'
        WHEN total_lifetime_spend >= 2000.00 THEN 'Silver'
        ELSE 'Bronze'
    END AS spend_tier
FROM customer_lifetime_spend
ORDER BY total_lifetime_spend DESC;


-- =============================================================================
-- Query 4: Weekend vs. Weekday Performance
-- Business Question:
--   Compare total order volume, units sold, and Average Order Value (AOV)
--   between weekends and weekdays by joining Fact_Sales with Dim_Date.
-- Logic:
--   - Uses COUNT(DISTINCT fs.order_id) to measure true order volume rather
--     than counting individual line items (Fact_Sales grain is order_item_id).
--   - AOV = total_revenue / COUNT(DISTINCT fs.order_id).
--   - Also reports avg_revenue_per_day by dividing by distinct active days so
--     weekends (2 days/week) and weekdays (5 days/week) can be compared fairly.
-- =============================================================================
SELECT
    CASE
        WHEN d.is_weekend = 1 THEN 'Weekend'
        ELSE 'Weekday'
    END                                                                     AS day_type,
    COUNT(DISTINCT d.date_key)                                              AS active_sales_days,
    COUNT(DISTINCT fs.order_id)                                             AS total_order_volume,
    SUM(fs.quantity_sold)                                                   AS total_units_sold,
    ROUND(SUM(fs.total_revenue), 2)                                         AS total_revenue,
    ROUND(
        SUM(fs.total_revenue) / NULLIF(COUNT(DISTINCT fs.order_id), 0),
        2
    )                                                                       AS average_order_value_aov,
    ROUND(
        COUNT(DISTINCT fs.order_id) / NULLIF(COUNT(DISTINCT d.date_key), 0),
        2
    )                                                                       AS avg_orders_per_day,
    ROUND(
        SUM(fs.total_revenue) / NULLIF(COUNT(DISTINCT d.date_key), 0),
        2
    )                                                                       AS avg_revenue_per_day
FROM Fact_Sales AS fs
INNER JOIN Dim_Date AS d
    ON fs.date_key = d.date_key
WHERE d.date_key <> 19000101
GROUP BY
    CASE
        WHEN d.is_weekend = 1 THEN 'Weekend'
        ELSE 'Weekday'
    END
ORDER BY day_type;
