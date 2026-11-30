"""
Idempotent database seeding utility for PostgreSQL (`customers`, `products`, `orders`).
Populates realistic sample records when tables are empty (or when reset=True).
"""

import argparse
from datetime import date
from sqlalchemy import text

from app.database.connection import get_database_engine


CUSTOMERS_DATA = [
    {"name": "Aarav Sharma", "city": "Mumbai"},
    {"name": "Priya Patel", "city": "Mumbai"},
    {"name": "Rohan Verma", "city": "Delhi"},
    {"name": "Ananya Iyer", "city": "Delhi"},
    {"name": "Vikram Kulkarni", "city": "Pune"},
    {"name": "Sneha Nair", "city": "Bangalore"},
    {"name": "Kabir Mehta", "city": "Mumbai"},
    {"name": "Neha Gupta", "city": "Delhi"},
    {"name": "Aditya Joshi", "city": "Pune"},
    {"name": "Alice Thomas", "city": "Bangalore"},
]

PRODUCTS_DATA = [
    {"name": "Wireless Mouse", "category": "Electronics", "price": 899.00},
    {"name": "Mechanical Keyboard", "category": "Electronics", "price": 3499.00},
    {"name": "USB-C Hub", "category": "Electronics", "price": 1499.00},
    {"name": "Noise Cancelling Headphones", "category": "Electronics", "price": 12999.00},
    {"name": "27-inch 4K Monitor", "category": "Electronics", "price": 24500.00},
    {"name": "Running Shoes", "category": "Footwear", "price": 2899.00},
    {"name": "Canvas Sneakers", "category": "Footwear", "price": 1299.00},
    {"name": "Cotton Polo Shirt", "category": "Clothing", "price": 950.00},
    {"name": "Denim Jacket", "category": "Clothing", "price": 2799.00},
    {"name": "Laptop Sleeve 15-inch", "category": "Accessories", "price": 749.00},
]


def seed_database(reset: bool = False) -> dict[str, int]:
    """Seed customers, products, and orders if empty (or after reset)."""
    engine = get_database_engine()
    with engine.begin() as conn:
        if reset:
            conn.execute(text("TRUNCATE TABLE orders, customers, products RESTART IDENTITY CASCADE"))

        existing_customers = conn.execute(text("SELECT COUNT(*) FROM customers")).scalar() or 0
        existing_products = conn.execute(text("SELECT COUNT(*) FROM products")).scalar() or 0
        existing_orders = conn.execute(text("SELECT COUNT(*) FROM orders")).scalar() or 0

        if existing_customers == 0:
            for row in CUSTOMERS_DATA:
                conn.execute(
                    text("INSERT INTO customers (name, city) VALUES (:name, :city)"),
                    row,
                )

        if existing_products == 0:
            for row in PRODUCTS_DATA:
                conn.execute(
                    text("INSERT INTO products (name, category, price) VALUES (:name, :category, :price)"),
                    row,
                )

        if existing_orders == 0:
            cust_rows = conn.execute(text("SELECT id, name FROM customers ORDER BY id")).fetchall()
            prod_rows = conn.execute(text("SELECT id, name, price FROM products ORDER BY id")).fetchall()
            cust_by_name = {r[1]: r[0] for r in cust_rows}
            prod_by_name = {r[1]: (r[0], float(r[2])) for r in prod_rows}

            orders_spec = [
                ("Aarav Sharma", "Wireless Mouse", 1, date(2026, 10, 2)),
                ("Aarav Sharma", "Noise Cancelling Headphones", 1, date(2026, 10, 14)),
                ("Priya Patel", "27-inch 4K Monitor", 1, date(2026, 10, 19)),
                ("Priya Patel", "USB-C Hub", 2, date(2026, 10, 21)),
                ("Rohan Verma", "Mechanical Keyboard", 1, date(2026, 10, 25)),
                ("Rohan Verma", "Running Shoes", 1, date(2026, 11, 1)),
                ("Ananya Iyer", "Denim Jacket", 2, date(2026, 11, 3)),
                ("Ananya Iyer", "Canvas Sneakers", 1, date(2026, 11, 5)),
                ("Vikram Kulkarni", "27-inch 4K Monitor", 1, date(2026, 11, 7)),
                ("Sneha Nair", "Cotton Polo Shirt", 3, date(2026, 11, 9)),
                ("Kabir Mehta", "Noise Cancelling Headphones", 1, date(2026, 11, 12)),
                ("Neha Gupta", "Laptop Sleeve 15-inch", 2, date(2026, 11, 15)),
                ("Aditya Joshi", "Mechanical Keyboard", 2, date(2026, 11, 18)),
                ("Alice Thomas", "Running Shoes", 2, date(2026, 11, 20)),
                ("Alice Thomas", "USB-C Hub", 1, date(2026, 11, 24)),
            ]

            for cname, pname, qty, order_dt in orders_spec:
                cid = cust_by_name[cname]
                pid, unit_price = prod_by_name[pname]
                conn.execute(
                    text(
                        "INSERT INTO orders (customer_id, product_id, amount, order_date) "
                        "VALUES (:cid, :pid, :amount, :order_date)"
                    ),
                    {
                        "cid": cid,
                        "pid": pid,
                        "amount": round(unit_price * qty, 2),
                        "order_date": order_dt,
                    },
                )

        counts = {
            "customers": conn.execute(text("SELECT COUNT(*) FROM customers")).scalar() or 0,
            "products": conn.execute(text("SELECT COUNT(*) FROM products")).scalar() or 0,
            "orders": conn.execute(text("SELECT COUNT(*) FROM orders")).scalar() or 0,
        }
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed NL2SQL PostgreSQL tables")
    parser.add_argument("--reset", action="store_true", help="Truncate and re-seed tables")
    args = parser.parse_args()
    counts = seed_database(reset=args.reset)
    print(f"Database seeded: {counts}")
