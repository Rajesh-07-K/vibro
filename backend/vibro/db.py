from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url.get_secret_value(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )


def get_session() -> Iterator[Session]:
    """One transaction per request: commit on success, roll back on any error."""
    with sessionmaker(get_engine(), expire_on_commit=False)() as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise


def database_status(engine: Engine) -> dict[str, str]:
    with engine.connect() as c:
        db, pg = c.execute(text("select current_database(), current_setting('server_version')")).one()
        gis = c.scalar(text("select extversion from pg_extension where extname = 'postgis'"))
        return {"database": db, "postgresql": pg, "postgis": gis or "NOT INSTALLED"}
