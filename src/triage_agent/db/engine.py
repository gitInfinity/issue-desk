"""The connection to Postgres."""

import logging

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


def create_db_engine(url: str) -> Engine:
    """Prepare a pool of connections. Nothing connects until the first query."""
    return create_engine(
        url,
        pool_pre_ping=True,  # Replace connections that died, e.g. after a Postgres restart.
        hide_parameters=True,  # Errors must not print the values we sent, such as issue text.
        connect_args={"connect_timeout": 3},  # Seconds. Don't hang when Postgres is down.
    )


def can_connect(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.error("database check failed: %r", str(getattr(error, "orig", None) or error))
        return False
    return True
