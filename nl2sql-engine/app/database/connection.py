#This module will be responsible for establishing a connection with PostgreSQL

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL


load_dotenv()  # Load environment variables from .env file


def get_database_engine():
    username = os.getenv("DB_USER")
    password = os.getenv("DB_PASSWORD")
    host = os.getenv("DB_HOST", "localhost")  # Default to localhost if not set
    port = int(os.getenv("DB_PORT", "5432"))  # Default PostgreSQL port is 5432
    database_name = os.getenv("DB_NAME")

    if not username or not password or not database_name:
        raise ValueError("Missing database configuration in .env")

    database_url = URL.create(
        drivername="postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database_name
    )

    return create_engine(
        database_url,
        pool_pre_ping=True
    )

