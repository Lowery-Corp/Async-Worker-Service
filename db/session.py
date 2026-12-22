import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

DATABASE_URL = os.getenv("TASK_DATABASE_URL", os.getenv("DATABASE_URL", "postgresql+psycopg://offload:offload@postgres:5432/offload_tasks"))
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

def get_session() -> Session:
    return SessionLocal()
