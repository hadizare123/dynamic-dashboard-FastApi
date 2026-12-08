"""Admin-only source metadata for the dashboard query canvas."""

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.models.sys_data_source import SysDataSource
from app.services.dashboard_query_builder import BuilderError, open_catalog


# The parent dashboard_queries router enforces require_admin and csrf_check.
router = APIRouter(prefix="/builder")


@contextmanager
def _catalog(db, source_id):
    source = db.get(SysDataSource, source_id)
    if source is None or not source.is_active:
        raise HTTPException(404, "منبع داده پیدا نشد یا غیرفعال است.")
    if source.source_kind != "DATABASE":
        raise HTTPException(422, "بوم اتصال فقط برای منبع دادهٔ دیتابیسی در دسترس است.")
    if not source.jdbc_url or not source.username:
        raise HTTPException(422, "ابتدا اتصال این دیتابیس را در تنظیمات منابع داده کامل کنید.")
    try:
        with open_catalog(source) as catalog:
            yield catalog
    except BuilderError as exc:
        raise HTTPException(422, str(exc)) from None
    except (SQLAlchemyError, ValueError, OSError, ImportError, NotImplementedError):
        raise HTTPException(503, "خواندن ساختار دیتابیس ممکن نشد؛ اتصال، درایور و دسترسی کاربر منبع داده را بررسی کنید.") from None


@router.get("/sources/{source_id}/schemas")
def get_schemas(source_id: int, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with _catalog(db, source_id) as catalog:
        schemas = catalog.schemas()
        default = catalog.inspector.default_schema_name
        return {"schemas": schemas, "default_schema": default if default in schemas else None}


@router.get("/sources/{source_id}/relations")
def get_relations(source_id: int, response: Response, schema_name: str = Query(min_length=1, max_length=256),
                  db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with _catalog(db, source_id) as catalog:
        return catalog.relations(schema_name)


@router.get("/sources/{source_id}/columns")
def get_columns(source_id: int, response: Response, schema_name: str = Query(min_length=1, max_length=256),
                relation: str = Query(min_length=1, max_length=256), include_labels: bool = False,
                db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with _catalog(db, source_id) as catalog:
        return catalog.columns(schema_name, relation, include_labels=include_labels)
