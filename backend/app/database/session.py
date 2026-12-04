from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
import os
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

def utc_now() -> datetime:
    """Return current UTC time as a naive datetime compatible with SQLite/PostgreSQL columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

# Project root: directory containing backend/, scripts/, frontend/
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

# Load .env if present
env_path = PROJECT_ROOT / ".env"
load_dotenv(dotenv_path=env_path)

# Determine stable SQLite database file path
db_file = PROJECT_ROOT / "nagrikai.db"
if not db_file.exists():
    fallback_db = PROJECT_ROOT / "civicai.db"
    if fallback_db.exists():
        db_file = fallback_db
    else:
        parent_db = PROJECT_ROOT.parent / "nagrikai.db"
        if parent_db.exists() and parent_db.stat().st_size > 0:
            db_file = parent_db

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL or DATABASE_URL in ("sqlite:///./nagrikai.db", "sqlite:///nagrikai.db", "sqlite:///./civicai.db", "sqlite:///civicai.db", "sqlite:///:memory:"):
    DATABASE_URL = f"sqlite:///{db_file.as_posix()}"
elif DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

connect_args = {}
engine_kwargs = {"echo": False}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}
else:
    engine_kwargs["pool_pre_ping"] = True
    engine_kwargs["pool_recycle"] = 300

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    **engine_kwargs
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def ensure_schema_columns():
    """Safely add newly introduced columns on existing databases without data loss."""
    with engine.connect() as conn:
        try:
            if DATABASE_URL.startswith("sqlite"):
                res = conn.execute(text("PRAGMA table_info(complaints)")).fetchall()
                cols = [r[1] for r in res]
                if cols and "assigned_officer_id" not in cols:
                    conn.execute(text("ALTER TABLE complaints ADD COLUMN assigned_officer_id INTEGER REFERENCES users(id)"))
                    conn.commit()
            else:
                conn.execute(text("ALTER TABLE complaints ADD COLUMN IF NOT EXISTS assigned_officer_id INTEGER REFERENCES users(id)"))
                conn.commit()
        except Exception:
            pass
