
import json

from sqlalchemy import inspect

from app.database.connection import get_database_engine


class SchemaInspector:

    def __init__(self, engine, schema="public"):
        self.engine = engine
        self.schema = schema
        self.inspector = inspect(engine)

    def inspect_database(self):

        schema_data = {
            "schema": self.schema,
            "tables": {},
            "views": []
        }

        # Discover all tables dynamically
        table_names = self.inspector.get_table_names(
            schema=self.schema
        )

        for table_name in table_names:

            table_info = self.inspect_table(table_name)

            schema_data["tables"][table_name] = table_info

        # Discover views
        view_names = self.inspector.get_view_names(
            schema=self.schema
        )

        schema_data["views"] = view_names

        return schema_data

    def inspect_table(self, table_name):

        table_info = {
            "columns": [],
            "primary_key": [],
            "foreign_keys": [],
            "unique_constraints": [],
            "indexes": []
        }

        # Extract columns
        columns = self.inspector.get_columns(
            table_name,
            schema=self.schema
        )

        for column in columns:

            column_info = {
                "name": column["name"],
                "type": str(column["type"]),
                "nullable": column["nullable"],
                "default": str(column["default"])
                if column["default"] is not None else None
            }

            table_info["columns"].append(column_info)

        # Extract primary keys
        pk_info = self.inspector.get_pk_constraint(
            table_name,
            schema=self.schema
        )

        table_info["primary_key"] = (
            pk_info.get("constrained_columns") or []
        )

        # Extract foreign keys
        foreign_keys = self.inspector.get_foreign_keys(
            table_name,
            schema=self.schema
        )

        for fk in foreign_keys:

            foreign_key_info = {
                "columns": fk["constrained_columns"],
                "references_table": fk["referred_table"],
                "references_columns": fk["referred_columns"]
            }

            table_info["foreign_keys"].append(
                foreign_key_info
            )

        # Extract unique constraints
        unique_constraints = self.inspector.get_unique_constraints(
            table_name,
            schema=self.schema
        )

        for constraint in unique_constraints:

            table_info["unique_constraints"].append({
                "name": constraint.get("name"),
                "columns": constraint.get("column_names") or []
            })

        # Extract indexes
        indexes = self.inspector.get_indexes(
            table_name,
            schema=self.schema
        )

        for index in indexes:

            table_info["indexes"].append({
                "name": index.get("name"),
                "columns": index.get("column_names") or [],
                "unique": index.get("unique", False)
            })

        return table_info

    def save_schema(self, schema_data, filename="schema.json"):

        with open(filename, "w", encoding="utf-8") as file:

            json.dump(
                schema_data,
                file,
                indent=4
            )

        print(f"Schema successfully saved to {filename}")


if __name__ == "__main__":

    engine = get_database_engine()

    try:
        inspector = SchemaInspector(engine)

        schema = inspector.inspect_database()

        inspector.save_schema(schema)

        print("\nDiscovered Tables:")

        for table_name in schema["tables"]:
            print(f"- {table_name}")

        print("\nTotal Tables:", len(schema["tables"]))

    finally:
        engine.dispose()

