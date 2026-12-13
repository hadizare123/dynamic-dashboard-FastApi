"""Admin-only source metadata for the dashboard query canvas."""

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.models.sys_data_source import SysDataSource
from app.services.dashboard_canvas_assistant import (
    AssistantRequest, AssistantUnavailable, build_scope, propose, validate_proposal,
)
from app.services.dashboard_canvas_sql import CanvasPlan, compile_canvas
from app.services.dashboard_manual_preview import check_manual_source, manual_select
from app.services.dashboard_query_builder import BuilderError, open_catalog


# The parent dashboard_queries router enforces require_admin and csrf_check.
router = APIRouter(prefix="/builder")


class ManualPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sql: str = Field(min_length=1, max_length=65_536)


def _preview_rows(conn, sql, *, manual=False):
    try:
        if manual:
            if conn.dialect.name == "postgresql":
                conn.exec_driver_sql("SET LOCAL standard_conforming_strings = on")
                conn = conn.execution_options(stream_results=True, max_row_buffer=101)
            # No bind processing: preserve percent signs and colons in editor SQL.
            result_context = conn.exec_driver_sql(sql, execution_options={"no_parameters": True})
        else:
            result_context = conn.exec_driver_sql(sql)
        with result_context as result:
            columns = list(result.keys())
            rows = result.fetchmany(101)
            return {
                'columns': columns,
                'rows': [[None if value is None else str(value)[:4000] for value in row] for row in rows[:100]],
                'more': len(rows) > 100,
            }
    except SQLAlchemyError:
        detail = 'اجرای کوئری روی این منبع ممکن نشد.'
        if manual:
            detail += ' نحو SQL، نام جدول‌ها و ستون‌ها و دسترسی حساب منبع را بررسی کنید. برای پیش‌نمایش به‌جای پارامترهای فرم مقدار نمونه بنویسید.'
        raise HTTPException(422, detail) from None


@router.post("/sources/{source_id}/preview")
def preview_canvas(source_id: int, payload: CanvasPlan, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with _catalog(db, source_id) as catalog:
        sql = compile_canvas(payload, catalog, limit=101)
        return _preview_rows(catalog.inspector.bind, sql)


@router.post("/sources/{source_id}/assistant/propose")
def assistant_propose(source_id: int, payload: AssistantRequest, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    try:
        with _catalog(db, source_id) as catalog:
            prepared = build_scope(payload, catalog)
        # Don't hold a database connection while waiting for the model.
        reply = propose(payload, *prepared)
        if reply['status'] == 'plan':
            with _catalog(db, source_id) as catalog:
                validate_proposal(reply, catalog)
        return reply
    except AssistantUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    except BuilderError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/sources/{source_id}/preview-sql")
def preview_manual_sql(source_id: int, payload: ManualPreview, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    with _catalog(db, source_id) as catalog:
        check_manual_source(catalog.dialect, source_id)
        sql = manual_select(payload.sql, catalog.dialect)
        return _preview_rows(catalog.inspector.bind, sql, manual=True)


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
