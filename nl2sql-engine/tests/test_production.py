"""
Automated unit & integration tests covering SQL safety validation,
API security hardening, rate limiting, caching, direct SQL, and dynamic NLP/GenAI queries.
"""

import os
import unittest

from fastapi.testclient import TestClient

from app.api.main import _query_cache, _rate_limiter, app
from app.database.seed import seed_database
from app.validation.sql_validator import SQLValidator


class ProductionNL2SQLTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("API_KEY", None)
        _rate_limiter.reset()
        _query_cache.clear()
        self._orig_rate_limit = _rate_limiter.max_requests

    def tearDown(self):
        os.environ.pop("API_KEY", None)
        _rate_limiter.max_requests = self._orig_rate_limit
        _rate_limiter.reset()
        _query_cache.clear()

    def test_validator_allows_safe_select_and_adds_limit(self):
        validator = SQLValidator(max_limit=500)
        res = validator.validate("SELECT id, name, city FROM customers WHERE city = 'Mumbai'")
        self.assertTrue(res["valid"], res)
        self.assertIn("LIMIT 500", res["sql"].upper())

    def test_validator_caps_excessive_limit(self):
        validator = SQLValidator(max_limit=500)
        res = validator.validate("SELECT * FROM customers LIMIT 999999")
        self.assertTrue(res["valid"], res)
        self.assertIn("LIMIT 500", res["sql"].upper())

    def test_validator_blocks_unsafe_sql(self):
        validator = SQLValidator(max_limit=500)
        malicious_queries = [
            "DROP TABLE customers;",
            "DELETE FROM orders WHERE id = 1;",
            "SELECT * FROM customers; DROP TABLE orders;",
            "WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d;",
            "SELECT * INTO temp_copy FROM customers;",
            "SELECT pg_sleep(10) FROM customers;",
            "SELECT * FROM pg_catalog.pg_tables;",
            "SELECT * FROM information_schema.tables;",
            "SELECT * FROM customers FOR UPDATE;",
        ]
        for sql in malicious_queries:
            with self.subTest(sql=sql):
                res = validator.validate(sql)
                self.assertFalse(res["valid"], f"Expected blocked: {sql}")

    def test_health_ready_and_security_headers(self):
        with TestClient(app) as client:
            res = client.get("/health")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"status": "ok"})
            self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
            self.assertIn("X-Request-ID", res.headers)
            self.assertIn("X-Process-Time-Ms", res.headers)

            ready = client.get("/health/ready")
            self.assertEqual(ready.status_code, 200)
            self.assertEqual(ready.json()["database"], "connected")

    def test_landing_and_dashboard_csp_headers(self):
        with TestClient(app) as client:
            for path in ("/", "/dashboard"):
                res = client.get(path)
                self.assertEqual(res.status_code, 200)
                self.assertIn("Content-Security-Policy", res.headers)
            asset = client.get("/assets/hero-scene.jpg")
            self.assertEqual(asset.status_code, 200)
            blocked = client.get("/assets/..%2F.env")
            self.assertIn(blocked.status_code, (400, 404))

    def test_api_key_auth_when_configured(self):
        os.environ["API_KEY"] = "super-secret-test-key"
        with TestClient(app) as client:
            self.assertEqual(client.get("/schema").status_code, 401)
            self.assertEqual(client.get("/schema", headers={"X-API-Key": "wrong"}).status_code, 401)
            self.assertEqual(
                client.get("/schema", headers={"X-API-Key": "super-secret-test-key"}).status_code,
                200,
            )

    def test_query_input_validation(self):
        with TestClient(app) as client:
            self.assertEqual(client.post("/query", json={"question": "   "}).status_code, 400)
            self.assertEqual(client.post("/query", json={"question": "a" * 1001}).status_code, 422)
            self.assertEqual(
                client.post("/query", json={"question": "Show customers", "mode": "invalid"}).status_code,
                422,
            )

    def test_rate_limiter(self):
        _rate_limiter.max_requests = 2
        with TestClient(app) as client:
            r1 = client.post("/query", json={"question": "Show all customers from Mumbai", "mode": "rule_based"})
            r2 = client.post("/query", json={"question": "Orders above 4000", "mode": "rule_based"})
            r3 = client.post("/query", json={"question": "Find products costing less than 2000", "mode": "rule_based"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertIn("Retry-After", r3.headers)

    def test_direct_sql_allowed_and_unsafe_blocked(self):
        seed_database(reset=False)
        with TestClient(app) as client:
            ok = client.post(
                "/query",
                json={"question": "SELECT name, price FROM products ORDER BY price DESC LIMIT 3"},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            data = ok.json()
            self.assertEqual(data["model_used"], "Direct SQL (Validated)")
            self.assertEqual(len(data["results"]), 3)

            bad = client.post(
                "/query",
                json={"question": "DELETE FROM customers"},
            )
            self.assertEqual(bad.status_code, 422)

    def test_dynamic_rule_based_multihop_agg_and_unknown_rejection(self):
        seed_database(reset=False)
        with TestClient(app) as client:
            # Multi-hop FK join: customers -> orders -> products + live categorical match ('Clothing')
            clothing = client.post(
                "/query",
                json={"question": "Customers who bought Clothing", "mode": "rule_based"},
            )
            self.assertEqual(clothing.status_code, 200, clothing.text)
            self.assertGreater(len(clothing.json()["results"]), 0)
            self.assertIn("JOIN", clothing.json()["sql"].upper())

            # Aggregation + GROUP BY + BFS join: orders -> customers
            agg = client.post(
                "/query",
                json={"question": "Total order amount per city", "mode": "rule_based"},
            )
            self.assertEqual(agg.status_code, 200, agg.text)
            self.assertIn("SUM(", agg.json()["sql"].upper())
            self.assertIn("GROUP BY", agg.json()["sql"].upper())

            # Unknown column/concept should fail with 422 instead of dumping full table
            unknown = client.post(
                "/query",
                json={"question": "Show customers whose salary is low", "mode": "rule_based"},
            )
            self.assertEqual(unknown.status_code, 422)

    def test_seeded_end_to_end_queries_and_cache(self):
        seed_database(reset=False)
        with TestClient(app) as client:
            r1 = client.post(
                "/query",
                json={"question": "Find products costing less than 2000", "mode": "genai"},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            data1 = r1.json()
            self.assertGreater(len(data1["results"]), 0)
            self.assertFalse(data1["cached"])
            self.assertIn("<", data1["sql"])

            r2 = client.post(
                "/query",
                json={"question": "Find products costing less than 2000", "mode": "genai"},
            )
            self.assertEqual(r2.status_code, 200)
            data2 = r2.json()
            self.assertTrue(data2["cached"])
            self.assertEqual(data2["results"], data1["results"])


if __name__ == "__main__":
    unittest.main()
