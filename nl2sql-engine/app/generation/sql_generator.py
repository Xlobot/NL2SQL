
from sqlalchemy import (
    MetaData,
    Table,
    select,
    and_,
    bindparam
)

from app.database.connection import get_database_engine


class SQLGenerator:

    def __init__(self):

        self.engine = get_database_engine()

        self.metadata = MetaData()

        # Reflect all tables from the public schema
        self.metadata.reflect(
            bind=self.engine,
            schema="public"
        )

        print("DATABASE TABLES REFLECTED:")

        for table_name in self.metadata.tables:
            print(table_name)

    
    def get_table(self, table_name):

        full_table_name = f"public.{table_name}"

        if full_table_name not in self.metadata.tables:
            raise ValueError(
            f"Table '{table_name}' does not exist."
        )

        return self.metadata.tables[full_table_name]

    
    def build_query(self, query_plan):

    # Step 1: Retrieve primary table
        primary_table = self.get_table(query_plan["from"])

    # Step 2: Start SELECT statement
        statement = select(primary_table)

    # Step 3: Build JOINs
        for join_info in query_plan["joins"]:

            left_table_name, left_column_name = (
                join_info["left"].split(".")
            )

            right_table_name, right_column_name = (
                join_info["right"].split(".")
            )

            left_table = self.get_table(left_table_name)
            right_table = self.get_table(right_table_name)

            join_condition = (
                left_table.c[left_column_name]
                == right_table.c[right_column_name]
            )

            statement = statement.join(
                right_table,
                join_condition
            )

    # Step 4: Build WHERE conditions
        conditions = []
        parameters = {}

        operator_map = {
            "=": lambda column, value: column == value,
            ">": lambda column, value: column > value,
            "<": lambda column, value: column < value,
            ">=": lambda column, value: column >= value,
            "<=": lambda column, value: column <= value
     }

        print("\nINPUT CONDITIONS:")
        print(query_plan["conditions"])

        for index, condition in enumerate(
            query_plan["conditions"]
        ):

            print("LOOP INDEX:", index)
            print("CURRENT CONDITION:", condition)

            table_name, column_name = (
            condition["column"].split(".")
        )

            table = self.get_table(table_name)
            column = table.c[column_name]

            operator = condition["operator"]

            if operator not in operator_map:
                raise ValueError(
                  f"Unsupported operator: {operator}"
            )

            parameter_name = f"param_{index}"

            conditions.append(
             operator_map[operator](
                column,
                bindparam(parameter_name)
            )
        )

            parameters[parameter_name] = condition["value"]

        print("\nFINAL CONDITIONS:", conditions)
        print("FINAL PARAMETERS:", parameters)

    # Step 5: Apply WHERE conditions
        if conditions:
            statement = statement.where(and_(*conditions))

        return statement, parameters


if __name__ == "__main__":

    generator = SQLGenerator()

    try:
        # Test query plan
        query_plan = {
            "select": ["customers.*"],
            "from": "customers",
            "joins": [
                {
                    "left": "customers.id",
                    "right": "orders.customer_id"
                }
            ],
            "conditions": [
                {
                    "column": "customers.city",
                    "operator": "=",
                    "value": "Delhi"
                },
                {
                    "column": "orders.amount",
                    "operator": "<",
                    "value": 7500
                }
            ],
            "order_by": [],
            "limit": None
        }

        statement, parameters = generator.build_query(
            query_plan
        )

        print("\nGENERATED SQL:")
        print(statement)

        print("\nPARAMETERS:")
        print(parameters)

        print("\nCOMPILED SQL:")
        print(
            statement.compile(
                generator.engine,
                compile_kwargs={"render_postcompile": True}
            )
        )

    except Exception as error:
        print("ERROR:", error)

    finally:
        generator.engine.dispose()
