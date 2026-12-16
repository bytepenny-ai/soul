"""Alembic environment for Soul's SQL schema (app/storage/sql/tables.py). Run by SchemaMigrator at start, or by hand:
.venv/bin/alembic -x url=mysql+pymysql://user:pass@host/soul upgrade head"""

from alembic import context
from sqlalchemy import create_engine

import app.storage.sql.platform_tables  # noqa: F401  registers the rest of the schema
from app.storage.sql.tables import metadata

url = context.get_x_argument(as_dictionary=True).get("url") or context.config.get_main_option("sqlalchemy.url")


def run() -> None:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, render_as_batch=url.startswith("sqlite"))
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
