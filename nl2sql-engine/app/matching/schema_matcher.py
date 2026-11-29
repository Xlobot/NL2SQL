import re
from sqlalchemy import inspect

from rapidfuzz import fuzz, process


from app.database.connection import get_database_engine

class SchemaMatcher:



    def __init__(self):
        self.engine = get_database_engine()
        self._inspector = None

        # Sample aliases hints
        self.table_aliases = {
            "customers": ["customer", "client", "buyer", "grahak"],
            "orders": ["order", "purchase", "transaction", "payslip"],
            "products": ["product", "item", "goods", "pickups"],
        }

        self.column_aliases = {
            "name": ["name", "customer name", "product name", "full name"],
            "city": ["location", "customer location", "town", "city"],
            "price": ["cost", "product cost", "unit price", "kismat"],
            "amount": ["order value", "order amount", "total amount"],
            "category": ["type", "product type"],
            "order_date": ["purchase date", "date of order"],
        }

    @property
    def inspector(self):
        if self._inspector is None:
            self._inspector = inspect(self.engine)
        return self._inspector

    @staticmethod
    def normalize(text):
        return text.lower().replace("_", "").strip()


    def get_schema(self):

        schema = {}

        tables = self.inspector.get_table_names(schema="public")

        print("\nTABLES FOUND:", tables)

        for table in tables:

            print(f"\nInspecting table: {table}")

            columns = self.inspector.get_columns(
             table,
             schema="public"
         )

            column_names = [
             column["name"] for column in columns
            ]

            print("Columns found:", column_names)

            schema[table] = column_names

        return schema


    def match_phrase(self,phrase,candidates, threshold = 70):
        """Match a phrase against candidate names and aliases"""


        phrase = self.normalize(phrase)

        #preferexct matches

        for candidate in candidates:
            if phrase == self.normalize(candidate):
                return candidate, 100




        #fuzzy matching fopr imperfect worfding.

        result = process.extractOne(
            phrase,
            candidates,
            scorer=fuzz.WRatio


        )

        if result and result[1] >= threshold:
            return result[0], result[1]

        return None, 0


    def match_tables(self, question,schema):
        question = self.normalize(question)
        matches = []


        for table in schema:

            aliases = self.table_aliases.get(table,[])

            candidates = [table] + aliases


            for candidate in candidates:
                candidate = self.normalize(candidate)

                if candidate in question:
                    matches.append({
                        "table": table,
                        "matched_phrase": candidate,
                        "score": 100
                    })
                    break

            else:
                matched, score = self.match_phrase(
                    question,
                    candidates
                )


                if matched:
                    matches.append({
                        "table": table,
                        "matched_phrase": matched,
                        "score": score

                    })


        return matches

    def match_columns(self, question, schema, matched_tables):

        question = self.normalize(question)
        matches = []

        matched_table_names = {
            item["table"] for item in matched_tables
        }

    # Rule 1: Location-based matching
        if "customers" in matched_table_names:

            location_pattern = r"\b(from|in|at)\s+([a-z]+)\b"

            location_match = re.search(
                location_pattern,
                question
            )

            if location_match:
             matches.append({
                    "table": "customers",
                    "column": "city",
                    "matched_phrase": location_match.group(0),
                    "score": 90
                })

    # Rule 2: Numeric comparison matching
        numeric_pattern = (
            r"\b(above|over|greater than|more than|higher than|"
            r"below|under|less than|lower than)\s+"
            r"(\d+(?:\.\d+)?)\b"
        )
        numeric_match = re.search(numeric_pattern, question)

        if numeric_match:
            if "orders" in matched_table_names:
                matches.append({
                    "table": "orders",
                    "column": "amount",
                    "matched_phrase": numeric_match.group(0),
                    "score": 90
                })
            if "products" in matched_table_names:
                matches.append({
                    "table": "products",
                    "column": "price",
                    "matched_phrase": numeric_match.group(0),
                    "score": 90
                })

    # Rule 3: Exact column-name and alias matching
        for table_match in matched_tables:
            table = table_match["table"]
            for column in schema[table]:
                aliases = self.column_aliases.get(column, [])
                candidates = [column] + aliases
                for candidate in candidates:
                    candidate = self.normalize(candidate)
                    if candidate and re.search(
                        rf"(?<!\w){re.escape(candidate)}(?!\w)",
                        question
                    ):
                        existing = any(
                            item["table"] == table
                            and item["column"] == column
                            for item in matches
                        )
                        if not existing:
                            matches.append({
                                "table": table,
                                "column": column,
                                "matched_phrase": candidate,
                                "score": 100
                            })
                        break

        return matches

    def match(self,question):

        schema = self.get_schema()


        table_matches = self.match_tables(
            question,
            schema


        )

        column_matches = self.match_columns(
            question,
            schema,
            table_matches
        )


        return {
            "question": question,
            "tables": table_matches,
            "columns": column_matches
        }


if __name__ == "__main__":

    matcher = SchemaMatcher()

    print("\nDATABASE CHECK:")
    print("Database:", matcher.engine.url.database)
    print("Host:", matcher.engine.url.host)

    schema = matcher.get_schema()

    print("\nDISCOVERED DATABASE SCHEMA:")
    print(schema)

    print("\nDISCOVERED TABLES:")
    print(matcher.inspector.get_table_names(schema="public"))

    question = (
        "Customers from Delhi with orders under 7500"
       
    )

    print("\nMATCHING RESULT:")
    print(matcher.match(question))

    matcher.engine.dispose()
