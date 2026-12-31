from alembic import context
from geoalchemy2 import alembic_helpers
from sqlalchemy import create_engine, text
from vibro.config import get_settings
from vibro.models import SCHEMAS, Base

# Callers (tests) may pass a URL explicitly; otherwise the application's own is used.
url = context.config.attributes.get("url") or get_settings().database_url.get_secret_value()


def include_name(name, type_, parent_names):
    return name in SCHEMAS if type_ == "schema" else True


with create_engine(url).connect() as connection:
    if not connection.scalar(text("select 1 from pg_extension where extname='postgis'")):
        raise SystemExit("PostGIS is not enabled in this database. Run scripts/setup_database.ps1 first.")
    connection.rollback()
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        include_object=alembic_helpers.include_object,
        process_revision_directives=alembic_helpers.writer,
        render_item=alembic_helpers.render_item,
    )
    with context.begin_transaction():
        context.run_migrations()
