import re

from app.matching.schema_matcher import SchemaMatcher

class QueryPlanner:

    def __init__(self):
        self.matcher = SchemaMatcher()
        self.inspector = self.matcher.inspector

    def extract_conditions(self, question, column_matches):

        question = question.lower()
        conditions = []


        print("COLUMN MATCHES: ", column_matches)

        # Extract city/location condition
        for match in column_matches:

            if match["column"] == "city":

                location = re.search(
                    r"\b(?:from|in|at)\s+([a-z]+)\b",
                    question
                )

                if location:
                    conditions.append({
                        "column": f'{match["table"]}.city',
                        "operator": "=",
                        "value": location.group(1).title()
                    })

            # Extract numeric comparison condition
            elif match["column"] in ("amount", "price"):

                numeric = re.search(
                    r"\b(above|over|greater than|more than|higher than|"
                    r"below|under|less than|lower than)\s+(\d+(?:\.\d+)?)\b",
                    question
                )

                if numeric:

                    operator_map = {
                        "above": ">",
                        "over": ">",
                        "greater than": ">",
                        "more than": ">",
                        "higher than": ">",
                        "below": "<",
                        "under": "<",
                        "less than": "<",
                        "lower than": "<",
                    }

                    phrase = numeric.group(1)
                    value = float(numeric.group(2))

                    if value.is_integer():
                        value = int(value)

                    conditions.append({
                        "column": f'{match["table"]}.{match["column"]}',
                        "operator": operator_map[phrase],
                        "value": value
                    })

        return conditions

    def discover_joins(self, tables):

        joins = []

        for table in tables:

            foreign_keys = self.inspector.get_foreign_keys(
                table,
                schema="public"
            )

            for fk in foreign_keys:

                referenced_table = fk["referred_table"]

                if referenced_table in tables:

                    for local_col, remote_col in zip(
                        fk["constrained_columns"],
                        fk["referred_columns"]
                    ):

                        joins.append({
                            "left": f"{referenced_table}.{remote_col}",
                            "right": f"{table}.{local_col}"
                        })

        return joins

    def build_plan(self, question):

        # Step 1: Match tables and columns
        matching_result = self.matcher.match(question)

        tables = [
            item["table"]
            for item in matching_result["tables"]
        ]

        columns = matching_result["columns"]

        if not tables:
            raise ValueError(
                "No matching tables found for the question."
            )

        # Step 2: Determine the primary table
        primary_table = tables[0]

        # Step 3: Determine filter conditions
        conditions = self.extract_conditions(
            question,
            columns
        )

        # Step 4: Discover relationships
        joins = self.discover_joins(tables)

        # Step 5: Construct Intermediate Representation
        query_plan = {
            "select": [f"{primary_table}.*"],
            "from": primary_table,
            "joins": joins,
            "conditions": conditions,
            "order_by": [],
            "limit": None
        }

        return query_plan


if __name__ == "__main__":

    planner = QueryPlanner()

    question = (
        
    
    
        "Customers from Delhi with orders under 7500"
    )

    print("\nUSER QUESTION:")
    print(question)

    print("\nGENERATED QUERY PLAN:")

    try:
        plan = planner.build_plan(question)
        print(plan)

    except Exception as error:
        print("ERROR:", error)

    finally:
        planner.matcher.engine.dispose()