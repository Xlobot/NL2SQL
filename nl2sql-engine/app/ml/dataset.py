"""
Training dataset for Text-to-SQL Gen AI model.
Generates input-target pairs tailored to the database schema.
"""

from typing import List, Dict

SCHEMA_PROMPT = (
    "Schema: customers(id, name, city) | "
    "orders(id, customer_id, product_id, amount, order_date) | "
    "products(id, name, category, price)"
)

# Comprehensive seed training data covering basic to complex SQL queries
TRAINING_EXAMPLES: List[Dict[str, str]] = [
    # ── Basic SELECTs ──────────────────────────────────────────
    {
        "question": "Show all customers",
        "sql": "SELECT * FROM customers;"
    },
    {
        "question": "List all products",
        "sql": "SELECT * FROM products;"
    },
    {
        "question": "Get all orders",
        "sql": "SELECT * FROM orders;"
    },
    {
        "question": "Show customer names and their cities",
        "sql": "SELECT name, city FROM customers;"
    },
    {
        "question": "List product names and prices",
        "sql": "SELECT name, price FROM products;"
    },
    {
        "question": "Show order amounts and dates",
        "sql": "SELECT amount, order_date FROM orders;"
    },
    {
        "question": "Display all product categories",
        "sql": "SELECT DISTINCT category FROM products;"
    },
    {
        "question": "List all distinct cities where customers live",
        "sql": "SELECT DISTINCT city FROM customers;"
    },

    # ── Single WHERE Filters ──────────────────────────────────
    {
        "question": "Show customers from Mumbai",
        "sql": "SELECT * FROM customers WHERE city = 'Mumbai';"
    },
    {
        "question": "Find customers living in Delhi",
        "sql": "SELECT * FROM customers WHERE city = 'Delhi';"
    },
    {
        "question": "List customers located in Pune",
        "sql": "SELECT * FROM customers WHERE city = 'Pune';"
    },
    {
        "question": "Find customers in Bangalore",
        "sql": "SELECT * FROM customers WHERE city = 'Bangalore';"
    },
    {
        "question": "Find products with price greater than 5000",
        "sql": "SELECT * FROM products WHERE price > 5000;"
    },
    {
        "question": "Find products costing less than 2000",
        "sql": "SELECT * FROM products WHERE price < 2000;"
    },
    {
        "question": "Show products with price above 10000",
        "sql": "SELECT * FROM products WHERE price > 10000;"
    },
    {
        "question": "List products priced under 1500",
        "sql": "SELECT * FROM products WHERE price < 1500;"
    },
    {
        "question": "Find products in Electronics category",
        "sql": "SELECT * FROM products WHERE category = 'Electronics';"
    },
    {
        "question": "Show products in Footwear category",
        "sql": "SELECT * FROM products WHERE category = 'Footwear';"
    },
    {
        "question": "List products in Clothing category",
        "sql": "SELECT * FROM products WHERE category = 'Clothing';"
    },
    {
        "question": "Show orders with amount greater than 5000",
        "sql": "SELECT * FROM orders WHERE amount > 5000;"
    },
    {
        "question": "Find orders under 3000",
        "sql": "SELECT * FROM orders WHERE amount < 3000;"
    },
    {
        "question": "Show orders with amount above 15000",
        "sql": "SELECT * FROM orders WHERE amount > 15000;"
    },
    {
        "question": "Orders above 4000",
        "sql": "SELECT * FROM orders WHERE amount > 4000;"
    },
    {
        "question": "Show products priced at most 3000",
        "sql": "SELECT * FROM products WHERE price <= 3000;"
    },
    {
        "question": "Find orders with amount at least 5000",
        "sql": "SELECT * FROM orders WHERE amount >= 5000;"
    },

    # ── Multi-Condition Filters (AND / OR / BETWEEN) ──────────
    {
        "question": "Find products in Electronics category with price less than 20000",
        "sql": "SELECT * FROM products WHERE category = 'Electronics' AND price < 20000;"
    },
    {
        "question": "Find products in Clothing with price above 1000",
        "sql": "SELECT * FROM products WHERE category = 'Clothing' AND price > 1000;"
    },
    {
        "question": "Show customers from Delhi or Mumbai",
        "sql": "SELECT * FROM customers WHERE city = 'Delhi' OR city = 'Mumbai';"
    },
    {
        "question": "Find orders with amount between 2000 and 8000",
        "sql": "SELECT * FROM orders WHERE amount >= 2000 AND amount <= 8000;"
    },
    {
        "question": "Find products with price between 500 and 5000",
        "sql": "SELECT * FROM products WHERE price >= 500 AND price <= 5000;"
    },

    # ── JOINs ──────────────────────────────────────────────────
    {
        "question": "Customers from Delhi with orders under 7500",
        "sql": "SELECT customers.* FROM customers JOIN orders ON customers.id = orders.customer_id WHERE customers.city = 'Delhi' AND orders.amount < 7500;"
    },
    {
        "question": "Customers from Mumbai who placed orders above 5000",
        "sql": "SELECT customers.* FROM customers JOIN orders ON customers.id = orders.customer_id WHERE customers.city = 'Mumbai' AND orders.amount > 5000;"
    },
    {
        "question": "Show all orders with customer names",
        "sql": "SELECT orders.id, customers.name, orders.amount FROM orders JOIN customers ON orders.customer_id = customers.id;"
    },
    {
        "question": "Show customer names and the orders they placed",
        "sql": "SELECT customers.name, orders.id, orders.amount FROM customers JOIN orders ON customers.id = orders.customer_id;"
    },
    {
        "question": "Find all orders for customer named Alice",
        "sql": "SELECT orders.* FROM orders JOIN customers ON orders.customer_id = customers.id WHERE customers.name = 'Alice';"
    },
    {
        "question": "Show orders with product names and order amounts",
        "sql": "SELECT orders.id, products.name, orders.amount FROM orders JOIN products ON orders.product_id = products.id;"
    },
    {
        "question": "Find products ordered by customers living in Delhi",
        "sql": "SELECT DISTINCT products.name FROM orders JOIN customers ON orders.customer_id = customers.id JOIN products ON orders.product_id = products.id WHERE customers.city = 'Delhi';"
    },
    {
        "question": "List customer names, product names, and amounts for all orders",
        "sql": "SELECT customers.name, products.name, orders.amount FROM orders JOIN customers ON orders.customer_id = customers.id JOIN products ON orders.product_id = products.id;"
    },

    # ── Aggregations, GROUP BY, ORDER BY, LIMIT ───────────────
    {
        "question": "How many customers are there?",
        "sql": "SELECT COUNT(*) FROM customers;"
    },
    {
        "question": "Count total number of orders",
        "sql": "SELECT COUNT(*) FROM orders;"
    },
    {
        "question": "Count how many customers are in each city",
        "sql": "SELECT city, COUNT(*) FROM customers GROUP BY city;"
    },
    {
        "question": "What is the total order amount for each customer?",
        "sql": "SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id;"
    },
    {
        "question": "What is the average price of products in each category?",
        "sql": "SELECT category, AVG(price) FROM products GROUP BY category;"
    },
    {
        "question": "What is the maximum order amount?",
        "sql": "SELECT MAX(amount) FROM orders;"
    },
    {
        "question": "What is the minimum product price?",
        "sql": "SELECT MIN(price) FROM products;"
    },
    {
        "question": "Find the average order value",
        "sql": "SELECT AVG(amount) FROM orders;"
    },
    {
        "question": "Show products ordered by price descending",
        "sql": "SELECT * FROM products ORDER BY price DESC;"
    },
    {
        "question": "Show products sorted by price from lowest to highest",
        "sql": "SELECT * FROM products ORDER BY price ASC;"
    },
    {
        "question": "What are the top 5 most expensive products?",
        "sql": "SELECT * FROM products ORDER BY price DESC LIMIT 5;"
    },
    {
        "question": "What is the cheapest product?",
        "sql": "SELECT * FROM products ORDER BY price ASC LIMIT 1;"
    },
    {
        "question": "Show the 3 largest orders by amount",
        "sql": "SELECT * FROM orders ORDER BY amount DESC LIMIT 3;"
    },
    {
        "question": "Show the most recent 10 orders",
        "sql": "SELECT * FROM orders ORDER BY order_date DESC LIMIT 10;"
    }
]


def format_model_input(question: str, schema: str = SCHEMA_PROMPT) -> str:
    """Format the text prompt for the sequence-to-sequence model."""
    return f"translate English to SQL | {schema} | Query: {question.strip()}"


def get_dataset() -> List[Dict[str, str]]:
    """Return formatted input and target pairs for model training."""
    dataset = []
    for item in TRAINING_EXAMPLES:
        dataset.append({
            "input_text": format_model_input(item["question"]),
            "target_text": item["sql"]
        })
    return dataset
