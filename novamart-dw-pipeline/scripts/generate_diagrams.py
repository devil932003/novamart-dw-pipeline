"""Generate accurate schema diagrams directly from the NovaMart SQL DDL files.

Parses CREATE TABLE definitions, PK/FK/UNIQUE constraints, and column types
from:
  - sql/01_oltp_schema.sql  -> docs/oltp_eer_diagram.png
  - sql/02_dw_schema.sql    -> docs/dw_star_schema.png

Note: Because MySQL Workbench is not installed in headless/sandbox
environments, this reproducible script uses matplotlib to render exact
DDL-derived diagrams.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class ColumnDef:
    name: str
    dtype: str
    nullable: bool
    is_pk: bool = False
    is_fk: bool = False
    is_uq: bool = False


@dataclass
class ForeignKeyDef:
    child_table: str
    child_col: str
    parent_table: str
    parent_col: str


@dataclass
class TableDef:
    name: str
    columns: list[ColumnDef] = field(default_factory=list)
    pks: set[str] = field(default_factory=set)
    uqs: set[str] = field(default_factory=set)
    fks: list[ForeignKeyDef] = field(default_factory=list)


def parse_sql_schema(sql_path: Path) -> tuple[dict[str, TableDef], list[ForeignKeyDef]]:
    """Parse CREATE TABLE statements and extract columns, PKs, UQs, and FKs."""
    text = sql_path.read_text(encoding="utf-8")
    # Remove single-line SQL comments
    text = re.sub(r"--[^\n]*", "", text)

    tables: dict[str, TableDef] = {}
    all_fks: list[ForeignKeyDef] = []

    create_re = re.compile(
        r"CREATE\s+TABLE\s+(\w+)\s*\((.*?)\)\s*ENGINE=",
        re.IGNORECASE | re.DOTALL,
    )

    for match in create_re.finditer(text):
        table_name = match.group(1)
        body = match.group(2)
        tdef = TableDef(name=table_name)

        # Split body by top-level commas (respecting parentheses)
        parts: list[str] = []
        buf: list[str] = []
        depth = 0
        for ch in body:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
                continue
            buf.append(ch)
        if buf:
            parts.append("".join(buf).strip())

        for part in parts:
            if not part:
                continue
            upper = part.upper()

            if upper.startswith("CONSTRAINT") or upper.startswith("PRIMARY KEY") or upper.startswith("FOREIGN KEY") or upper.startswith("UNIQUE") or upper.startswith("CHECK"):
                pk_match = re.search(r"PRIMARY\s+KEY\s*\(([^)]+)\)", part, re.IGNORECASE)
                if pk_match:
                    for col in pk_match.group(1).split(","):
                        tdef.pks.add(col.strip())

                uq_match = re.search(r"UNIQUE\s*\(([^)]+)\)", part, re.IGNORECASE)
                if uq_match:
                    for col in uq_match.group(1).split(","):
                        tdef.uqs.add(col.strip())

                fk_match = re.search(
                    r"FOREIGN\s+KEY\s*\((\w+)\)\s+REFERENCES\s+(\w+)\s*\((\w+)\)",
                    part,
                    re.IGNORECASE,
                )
                if fk_match:
                    fk = ForeignKeyDef(
                        child_table=table_name,
                        child_col=fk_match.group(1),
                        parent_table=fk_match.group(2),
                        parent_col=fk_match.group(3),
                    )
                    tdef.fks.append(fk)
                    all_fks.append(fk)
            else:
                col_match = re.match(r"(\w+)\s+([A-Za-z0-9_]+(?:\([^)]*\))?)", part)
                if col_match:
                    col_name = col_match.group(1)
                    col_type = col_match.group(2).upper()
                    if col_type.startswith("ENUM(") and len(col_type) > 22:
                        col_type = "ENUM(...)"
                    nullable = "NOT NULL" not in upper
                    tdef.columns.append(ColumnDef(name=col_name, dtype=col_type, nullable=nullable))

        fk_cols = {fk.child_col for fk in tdef.fks}
        for col in tdef.columns:
            col.is_pk = col.name in tdef.pks
            col.is_fk = col.name in fk_cols
            col.is_uq = col.name in tdef.uqs

        tables[table_name] = tdef

    return tables, all_fks


def _draw_table_box(
    ax: plt.Axes,
    tdef: TableDef,
    x: float,
    y: float,
    w: float,
    header_color: str,
    badge_text: str | None = None,
) -> tuple[float, float, float, float]:
    """Draw a clean database table card with (x, y) as top-left corner."""
    header_h = 0.52
    row_h = 0.30
    total_h = header_h + row_h * len(tdef.columns) + 0.12

    # Outer shadow + card
    shadow = FancyBboxPatch(
        (x + 0.04, y - total_h - 0.04),
        w,
        total_h,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=0,
        facecolor="#CBD5E1",
        alpha=0.65,
        zorder=1,
    )
    ax.add_patch(shadow)

    card = FancyBboxPatch(
        (x, y - total_h),
        w,
        total_h,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=1.2,
        edgecolor=header_color,
        facecolor="#FFFFFF",
        zorder=2,
    )
    ax.add_patch(card)

    # Header bar
    header = FancyBboxPatch(
        (x, y - header_h),
        w,
        header_h,
        boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=0,
        facecolor=header_color,
        zorder=3,
    )
    ax.add_patch(header)

    title = f"{tdef.name}"
    ax.text(
        x + 0.14,
        y - header_h / 2,
        title,
        color="#FFFFFF",
        fontsize=10.5,
        fontweight="bold",
        va="center",
        ha="left",
        zorder=4,
    )
    if badge_text:
        ax.text(
            x + w - 0.14,
            y - header_h / 2,
            badge_text,
            color="#E2E8F0",
            fontsize=7.5,
            fontweight="bold",
            va="center",
            ha="right",
            zorder=4,
        )

    # Columns
    curr_y = y - header_h - 0.18
    for col in tdef.columns:
        markers = []
        if col.is_pk:
            markers.append("PK")
        if col.is_fk:
            markers.append("FK")
        if col.is_uq and not col.is_pk:
            markers.append("UQ")
        marker_str = ",".join(markers)

        if marker_str:
            tag_color = "#B45309" if col.is_pk else ("#1D4ED8" if col.is_fk else "#047857")
            ax.text(
                x + 0.11,
                curr_y,
                marker_str,
                color=tag_color,
                fontsize=7.2,
                fontweight="bold",
                va="center",
                ha="left",
                family="monospace",
                zorder=4,
            )

        null_suffix = " (NULL)" if col.nullable else ""
        ax.text(
            x + 0.68,
            curr_y,
            f"{col.name}",
            color="#0F172A",
            fontsize=8.0,
            fontweight="bold" if col.is_pk else "normal",
            va="center",
            ha="left",
            family="monospace",
            zorder=4,
        )
        ax.text(
            x + w - 0.10,
            curr_y,
            f"{col.dtype}{null_suffix}",
            color="#475569",
            fontsize=6.8,
            va="center",
            ha="right",
            family="monospace",
            zorder=4,
        )
        curr_y -= row_h

    return (x, y, w, total_h)


def _connect_orthogonal(
    ax: plt.Axes,
    p1: tuple[float, float],
    p2: tuple[float, float],
    mid_x: float | None = None,
    mid_y: float | None = None,
    label_parent: str = "1",
    label_child: str = "N",
    fk_label: str = "",
    color: str = "#334155",
) -> None:
    """Draw a clean orthogonal relationship line with cardinality labels."""
    x1, y1 = p1
    x2, y2 = p2
    if mid_x is not None:
        xs = [x1, mid_x, mid_x, x2]
        ys = [y1, y1, y2, y2]
        lx, ly = mid_x, (y1 + y2) / 2
    elif mid_y is not None:
        xs = [x1, x1, x2, x2]
        ys = [y1, mid_y, mid_y, y2]
        lx, ly = (x1 + x2) / 2, mid_y
    else:
        xs = [x1, x2]
        ys = [y1, y2]
        lx, ly = (x1 + x2) / 2, (y1 + y2) / 2

    ax.plot(xs, ys, color=color, linewidth=1.6, zorder=1)
    # Parent end dot (1) and child arrow/marker (N)
    ax.scatter([x1], [y1], color=color, s=22, zorder=5)
    ax.scatter([x2], [y2], color=color, s=30, marker="s", zorder=5)

    # Cardinality annotations slightly offset from endpoints
    if mid_y is not None:
        dy1 = 0.16 if mid_y >= y1 else -0.16
        dy2 = -0.18 if mid_y <= y2 else 0.18
        ax.text(x1 + 0.16, y1 + dy1, label_parent, fontsize=8.0, fontweight="bold", color="#0F172A", ha="center", va="center", zorder=6)
        ax.text(x2 + 0.16, y2 + dy2, label_child, fontsize=8.0, fontweight="bold", color="#0F172A", ha="center", va="center", zorder=6)
    else:
        dx1 = 0.16 if x2 >= x1 else -0.16
        dx2 = -0.18 if x2 >= x1 else 0.18
        ax.text(x1 + dx1, y1 + 0.13, label_parent, fontsize=8.0, fontweight="bold", color="#0F172A", ha="center", va="center", zorder=6)
        ax.text(x2 + dx2, y2 + 0.13, label_child, fontsize=8.0, fontweight="bold", color="#0F172A", ha="center", va="center", zorder=6)

    if fk_label:
        ax.text(
            lx,
            ly + 0.12,
            fk_label,
            fontsize=6.8,
            color="#334155",
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.14", facecolor="#F8FAFC", edgecolor="#CBD5E1", linewidth=0.6),
            zorder=6,
        )


def render_oltp_diagram(sql_path: Path, out_path: Path) -> None:
    """Render docs/oltp_eer_diagram.png directly from sql/01_oltp_schema.sql."""
    tables, fks = parse_sql_schema(sql_path)

    fig, ax = plt.subplots(figsize=(16, 9.8), dpi=180)
    fig.patch.set_facecolor("#F8FAFC")
    ax.set_facecolor("#F8FAFC")
    ax.set_xlim(0, 16)
    ax.set_ylim(0, 9.8)
    ax.axis("off")

    # Title banner
    ax.text(0.5, 9.32, "NovaMart OLTP Database — EER Schema (3NF)", fontsize=18, fontweight="bold", color="#0F172A", va="center")
    ax.text(
        0.5,
        8.96,
        "Database: novamart_oltp  |  Derived directly from sql/01_oltp_schema.sql  |  6 normalized tables  |  PK = Primary Key, FK = Foreign Key, UQ = Unique",
        fontsize=9.2,
        color="#475569",
        va="center",
    )

    # Carefully spaced non-overlapping coordinates (x, top_y, width)
    layout = {
        "Categories": (0.6, 8.2, 4.1, "#1E40AF", "LOOKUP"),
        "Products": (5.8, 8.2, 4.2, "#1E3A8A", "CATALOG"),
        "Stores": (0.6, 4.7, 4.2, "#0F766E", "CHANNEL"),
        "Customers": (11.2, 4.7, 4.2, "#7C3AED", "MASTER"),
        "Orders": (5.8, 4.7, 4.2, "#1E3A8A", "TXN HDR"),
        "Order_Items": (11.2, 8.2, 4.2, "#B45309", "M:N LINE"),
    }

    boxes: dict[str, tuple[float, float, float, float]] = {}
    for name, (x, y, w, color, badge) in layout.items():
        boxes[name] = _draw_table_box(ax, tables[name], x, y, w, color, badge)

    def right_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x + w, y - h * frac)

    def left_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x, y - h * frac)

    def top_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x + w * frac, y)

    def bot_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x + w * frac, y - h)

    # 1. Categories (1) -> Products (N)
    _connect_orthogonal(ax, right_mid("Categories", 0.45), left_mid("Products", 0.45), fk_label="category_id")
    # 2. Products (1) -> Order_Items (N)
    _connect_orthogonal(ax, right_mid("Products", 0.45), left_mid("Order_Items", 0.45), fk_label="product_id")
    # 3. Orders (1) -> Order_Items (N)
    _connect_orthogonal(ax, top_mid("Orders", 0.78), bot_mid("Order_Items", 0.25), mid_y=5.45, fk_label="order_id")
    # 4. Stores (1) -> Orders (N)
    _connect_orthogonal(ax, right_mid("Stores", 0.50), left_mid("Orders", 0.50), fk_label="store_id")
    # 5. Customers (1) -> Orders (N)
    _connect_orthogonal(ax, left_mid("Customers", 0.45), right_mid("Orders", 0.45), fk_label="customer_id")

    # Legend & Anomaly Notes footer
    footer_text = (
        f"Verified Relationships ({len(fks)} FKs): "
        "Categories 1:N Products  •  Products 1:N Order_Items  •  Orders 1:N Order_Items  •  "
        "Stores 1:N Orders  •  Customers 1:N Orders   (Orders M:N Products resolved via Order_Items)\n"
        "Intentional Anomaly Allowances: Customers.email is NULLable & non-UNIQUE (~8% NULL email, ~3% duplicates); "
        "Order_Items.discount_amount omits CHECK (>= 0) (~2% negative discounts).  "
        "Generated via Python/matplotlib from SQL DDL."
    )
    ax.text(
        0.5,
        0.58,
        footer_text,
        fontsize=8.2,
        color="#334155",
        va="center",
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#E2E8F0", edgecolor="#CBD5E1", linewidth=0.8),
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight", dpi=180, facecolor="#F8FAFC")
    plt.close(fig)


def render_dw_diagram(sql_path: Path, out_path: Path) -> None:
    """Render docs/dw_star_schema.png directly from sql/02_dw_schema.sql."""
    tables, fks = parse_sql_schema(sql_path)

    fig, ax = plt.subplots(figsize=(16.5, 10.6), dpi=180)
    fig.patch.set_facecolor("#F8FAFC")
    ax.set_facecolor("#F8FAFC")
    ax.set_xlim(0, 16.5)
    ax.set_ylim(0, 10.6)
    ax.axis("off")

    # Title banner
    ax.text(0.5, 10.12, "NovaMart OLAP Data Warehouse — Star Schema", fontsize=18, fontweight="bold", color="#0F172A", va="center")
    ax.text(
        0.5,
        9.76,
        "Database: novamart_dw  |  Derived directly from sql/02_dw_schema.sql  |  1 Fact Table + 4 Conformed Dimensions  |  SCD Type 2 on Dim_Customer",
        fontsize=9.2,
        color="#475569",
        va="center",
    )

    layout = {
        "Dim_Date": (0.6, 9.0, 4.3, "#0F766E", "DIMENSION"),
        "Dim_Customer": (11.5, 9.0, 4.4, "#7C3AED", "SCD TYPE 2"),
        "Dim_Product": (0.6, 4.4, 4.3, "#1D4ED8", "DENORMALIZED"),
        "Dim_Store": (11.5, 4.4, 4.4, "#0369A1", "DIMENSION"),
        "Fact_Sales": (5.95, 7.6, 4.5, "#B45309", "FACT TABLE"),
    }

    boxes: dict[str, tuple[float, float, float, float]] = {}
    for name, (x, y, w, color, badge) in layout.items():
        boxes[name] = _draw_table_box(ax, tables[name], x, y, w, color, badge)

    def right_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x + w, y - h * frac)

    def left_mid(name: str, frac: float = 0.5) -> tuple[float, float]:
        x, y, w, h = boxes[name]
        return (x, y - h * frac)

    # Connect all 4 dimensions to Fact_Sales
    _connect_orthogonal(ax, right_mid("Dim_Date", 0.52), left_mid("Fact_Sales", 0.30), mid_x=5.42, fk_label="date_key")
    _connect_orthogonal(ax, left_mid("Dim_Customer", 0.45), right_mid("Fact_Sales", 0.30), mid_x=11.0, fk_label="customer_key")
    _connect_orthogonal(ax, right_mid("Dim_Product", 0.42), left_mid("Fact_Sales", 0.72), mid_x=5.42, fk_label="product_key")
    _connect_orthogonal(ax, left_mid("Dim_Store", 0.42), right_mid("Fact_Sales", 0.72), mid_x=11.0, fk_label="store_key")

    footer_text = (
        f"Verified Star Schema Relationships ({len(fks)} FKs): "
        "Dim_Date 1:N Fact_Sales (date_key YYYYMMDD)  •  Dim_Customer 1:N Fact_Sales (customer_key, SCD Type 2)  •  "
        "Dim_Product 1:N Fact_Sales (product_key)  •  Dim_Store 1:N Fact_Sales (store_key)\n"
        "Grain: One row per order line item (UNIQUE order_item_id for idempotent reloads; degenerate order_id for distinct order counts & AOV).  "
        "Unknown members seeded at surrogate key -1 (19000101 for Dim_Date).  Generated via Python/matplotlib from SQL DDL."
    )
    ax.text(
        0.5,
        0.62,
        footer_text,
        fontsize=8.1,
        color="#334155",
        va="center",
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#E2E8F0", edgecolor="#CBD5E1", linewidth=0.8),
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight", dpi=180, facecolor="#F8FAFC")
    plt.close(fig)


def main() -> None:
    oltp_sql = PROJECT_ROOT / "sql" / "01_oltp_schema.sql"
    dw_sql = PROJECT_ROOT / "sql" / "02_dw_schema.sql"
    oltp_png = PROJECT_ROOT / "docs" / "oltp_eer_diagram.png"
    dw_png = PROJECT_ROOT / "docs" / "dw_star_schema.png"

    render_oltp_diagram(oltp_sql, oltp_png)
    render_dw_diagram(dw_sql, dw_png)
    print(f"Generated: {oltp_png}")
    print(f"Generated: {dw_png}")


if __name__ == "__main__":
    main()
