from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from regulaai.config import settings


def make_engine(url: str | None = None) -> Engine:
    """Created on demand, so importing this module never opens a connection."""
    return create_engine(url or settings.sqlalchemy_url, pool_pre_ping=True)


def make_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(engine or make_engine(), expire_on_commit=False)