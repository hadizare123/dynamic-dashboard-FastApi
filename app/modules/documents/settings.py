import os
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.Directory.database import engine as dashboard_engine
from app.local_settings import load_local_settings

load_local_settings()

archive_engine = create_engine(dashboard_engine.url.set(database="document_archive"), pool_pre_ping=True)
demo_root = Path(__file__).resolve().parents[3] / "archive_demo"


def initialize():
    with dashboard_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname='document_archive'")):
            conn.exec_driver_sql("CREATE DATABASE document_archive")
    with archive_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS archive_settings (id integer PRIMARY KEY CHECK (id=1), root_path text NOT NULL)")
        conn.exec_driver_sql("ALTER TABLE archive_settings ADD COLUMN IF NOT EXISTS pdf_root_path text")
        conn.execute(text("INSERT INTO archive_settings (id, root_path) VALUES (1,:path) ON CONFLICT (id) DO NOTHING"),
                     {"path": str(Path(os.getenv("DOCUMENT_ARCHIVE_ROOT") or demo_root).resolve())})


def archive_root():
    with archive_engine.connect() as conn:
        return Path(conn.execute(text("SELECT root_path FROM archive_settings WHERE id=1")).scalar_one())


def _configured_paths(key):
    return [Path(item.strip()) for item in os.getenv(key, '').split(os.pathsep) if item.strip()]


def _available_paths(candidates):
    return list(dict.fromkeys(str(path.resolve()) for path in candidates
                              if path.is_absolute() and path != Path(path.anchor) and path.is_dir()))


def allowed_roots(root=None):
    return _available_paths([Path(root) if root is not None else archive_root(),
                             demo_root, *_configured_paths('DOCUMENT_ARCHIVE_LOCATIONS')])


def allowed_pdf_roots():
    return _available_paths(_configured_paths('DOCUMENT_ARCHIVEPDF_LOCATIONS'))


def _settings_response(root, pdf_root):
    pdf_locations = allowed_pdf_roots()
    return {
        'root_path': root,
        'locations': allowed_roots(root),
        'pdf_root_path': pdf_root if pdf_root in pdf_locations else next(iter(pdf_locations), ''),
        'pdf_locations': pdf_locations,
    }


def get_settings():
    with archive_engine.connect() as conn:
        root, pdf_root = conn.execute(text(
            'SELECT root_path, pdf_root_path FROM archive_settings WHERE id=1'
        )).one()
    return _settings_response(root, pdf_root)


def _validate_path(value, allowed, message):
    if value not in allowed:
        raise HTTPException(422, message)
    try:
        path = Path(value).resolve(strict=True)
        if path == Path(path.anchor):
            raise ValueError()
        with os.scandir(path) as entries:
            next(entries, None)
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(422, 'مسیر کامل یک پوشه موجود و قابل خواندن روی سرور را وارد کنید.') from None
    return str(path)


def save_settings(*, root_path=None, pdf_root_path=None):
    if root_path is None and pdf_root_path is None:
        return get_settings()
    with archive_engine.begin() as conn:
        root, pdf_root = conn.execute(text(
            'SELECT root_path, pdf_root_path FROM archive_settings WHERE id=1 FOR UPDATE'
        )).one()
        if root_path is not None:
            root = _validate_path(root_path, allowed_roots(root), 'یکی از پوشه‌های مجاز بایگانی را انتخاب کنید.')
        if pdf_root_path is not None:
            pdf_root = _validate_path(pdf_root_path, allowed_pdf_roots(), 'یکی از پوشه‌های مجاز ذخیره PDF را انتخاب کنید.')
        conn.execute(text('UPDATE archive_settings SET root_path=:root, pdf_root_path=:pdf_root WHERE id=1'),
                     {'root': root, 'pdf_root': pdf_root})
    return _settings_response(root, pdf_root)


if __name__ == "__main__":
    initialize()
