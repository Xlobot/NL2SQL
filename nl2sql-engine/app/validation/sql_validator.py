
import sqlglot
from sqlglot import exp
from sqlalchemy import inspect
from app.database.connection import get_database_engine


class SQLValidator:

    def validate(self, sql):

        try:
            statements = sqlglot.parse(
                sql,
                read="postgres"
            )

            # Reject empty SQL
            if not statements:
                raise ValueError("SQL query is empty.")

            # Reject multiple statements
            if len(statements) != 1:
                raise ValueError(
                    "Multiple SQL statements are not allowed."
                )

            parsed_query = statements[0]

            # Allow SELECT statements only
            if not isinstance(parsed_query, exp.Select):
                raise ValueError(
                    "Only SELECT queries are allowed."
                )
            # Reject SELECT queries without columns
            if not parsed_query.expressions:
                raise ValueError(
                 "SELECT query must specify at least one column or expression."
                )
            
            self.validate_tables(parsed_query)
            self.validate_columns(parsed_query)
            

            return {
                "valid": True,
                "message": "SQL validation successful.",
                "sql": parsed_query.sql(dialect="postgres")
            }

        except sqlglot.errors.ParseError as error:

            return {
                "valid": False,
                "message": f"SQL syntax error: {error}"
            }

        except ValueError as error:

            return  {
                "valid": False,
                 "message": str(error)
            
            }


    def __init__(self):
            self.engine = get_database_engine()
            self.inspector = inspect(self.engine)

            self.valid_tables = set(
                self.inspector.get_table_names(schema="public")
             )



    def validate_tables(self, parsed_query):

        referenced_tables = {
            table.name
            for table in parsed_query.find_all(exp.Table)
        }

        invalid_tables = referenced_tables - self.valid_tables

        if invalid_tables:
            raise ValueError(
                f"Unknown tables: {', '.join(sorted(invalid_tables))}"
        )   

    def validate_columns(self, parsed_query):

    # Get all tables referenced in the query
        tables = {
            table.name: table.alias_or_name
            for table in parsed_query.find_all(exp.Table)
        }

    # Map aliases to actual table names
        alias_map = {
            alias: table_name
            for table_name, alias in tables.items()
        }
        print("TABLE MAP:", tables)
        print("ALIAS MAP:", alias_map)
         

    # Get columns for every referenced table
        schema_columns = {}

        for table_name in tables:

            schema_columns[table_name] = {
                col["name"]
                for col in self.inspector.get_columns(
                    table_name,
                    schema="public"
                )
            }

        # Validate every column
        for column in parsed_query.find_all(exp.Column):
            

            column_name = column.name
            table_name = column.table
            
            print("COLUMN:", column.name)
            print("TABLE ALIAS:", column.table)
         # Ignore wildcard selections
            if column.is_star:
                continue

        # Case 1: Qualified column (customers.city)
            if table_name:

                actual_table = alias_map.get(
                    table_name,
                    table_name
                )
                print("RESOLVED TABLE:", actual_table)

                if actual_table not in schema_columns:
                    raise ValueError(
                        f"Unknown table: {actual_table}"
                    )

                print("AVAILABLE COLUMNS:", schema_columns[actual_table])
                print("COLUMN EXISTS:", column_name in schema_columns[actual_table])

                if column_name not in schema_columns[actual_table]:
                    raise ValueError(
                        f"Unknown column '{column_name}' "
                        f"in table '{actual_table}'."
                    )

        # Case 2: Unqualified column (SELECT city)
            else:

                matching_tables = [
                    table
                    for table, columns in schema_columns.items()
                    if column_name in columns
                ]

                if not matching_tables:
                    raise ValueError(
                        f"Unknown column: '{column_name}'."
                    )

                if len(matching_tables) > 1:
                    raise ValueError(
                        f"Ambiguous column: '{column_name}'. "
                        f"Found in tables: {matching_tables}"
                )

if __name__ == "__main__":

    print("SQL VALIDATOR TEST STARTED")

    validator = SQLValidator()

    test_queries = [
    "SELECT c.unknown_column FROM customers AS c"
    ]
        
        

    for query in test_queries:
        print("\n" + "=" * 50)
        print("TEST QUERY:")
        print(query)

        print("\nVALIDATION RESULT:")
        result = validator.validate(query)
        print(result)

    print("\nSQL VALIDATOR TEST COMPLETED")