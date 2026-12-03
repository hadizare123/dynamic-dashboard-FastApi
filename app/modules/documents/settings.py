import os
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.Directory.database import engine as dashboard_engine

archive_engine = create_engine(dashboard_engine.url.set(database="document_archive"), pool_pre_ping=True)
demo_root = Path(__file__).resolve().parents[3] / "archive_demo"


def initialize():
    with dashboard_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname='document_archive'")):
            conn.exec_driver_sql("CREATE DATABASE document_archive")
    with archive_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS archive_settings (id integer PRIMARY KEY CHECK (id=1), root_path text NOT NULL)")
        conn.execute(text("INSERT INTO archive_settings VALUES (1,:path) ON CONFLICT (id) DO NOTHING"),
                     {"path": str(Path(os.getenv("DOCUMENT_ARCHIVE_ROOT") or demo_root).resolve())})


def archive_root():
    with archive_engine.connect() as conn:
        return Path(conn.execute(text("SELECT root_path FROM archive_settings WHERE id=1")).scalar_one())


def allowed_roots():
    configured = os.getenv("DOCUMENT_ARCHIVE_LOCATIONS", "").split(os.pathsep)
    candidates = [archive_root(), demo_root, *(Path(item.strip()) for item in configured if item.strip())]
    return list(dict.fromkeys(str(path.resolve()) for path in candidates
                              if path.is_absolute() and path != Path(path.anchor) and path.is_dir()))


def save_root(value):
    if value not in allowed_roots():
        raise HTTPException(422, "یکی از پوشه‌های مجاز بایگانی را انتخاب کنید.")
    try:
        path = Path(value.strip())
        if not path.is_absolute() or not path.is_dir() or path == Path(path.anchor):
            raise ValueError()
        path = path.resolve(strict=True)
        with os.scandir(path) as entries:
            next(entries, None)
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(422, "مسیر کامل یک پوشه موجود و قابل خواندن روی سرور را وارد کنید.") from None
    with archive_engine.begin() as conn:
        conn.execute(text("UPDATE archive_settings SET root_path=:path WHERE id=1"), {"path":str(path)})
    return path


if __name__ == "__main__":
    initialize()
