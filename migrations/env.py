"""Alembic runs this file for every command. It says which database and which tables to use."""

from alembic import context

from triage_agent import models  # noqa: F401  Importing it registers every table on Base.
from triage_agent.core.config import Settings
from triage_agent.core.logging_config import setup_logging
from triage_agent.db.base import Base
from triage_agent.db.engine import create_db_engine

settings = Settings()
setup_logging(settings.log_level)
url = settings.database_url.get_secret_value()

if context.is_offline_mode():  # `--sql`: print the SQL instead of running it.
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_db_engine(url).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
