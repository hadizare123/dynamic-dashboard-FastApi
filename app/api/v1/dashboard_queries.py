from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.v1.auth import csrf_check, require_admin, require_system
from app.api.v1.dashboard_query_builder import router as builder_router
from app.api.v1.dashboard_sources import router as sources_router
from app.Directory.database import get_db
from app.models.dashboard_meta import SysDashboardQuery
from app.models.sys_data_source import SysDataSource
from app.schemas.dashboard_query_parameters import (
    DateParameterDefinition,
    DateParameterRequest,
)
from app.services.dashboard_query_sql import sql_bind_names
from app.services.QueryExecutionService import QueryExecutionService


router = APIRouter(
    prefix="/api/admin/dashboard/queries",
    tags=["Dashboard Queries"],
    dependencies=[Depends(require_system("dashboard")), Depends(require_admin), Depends(csrf_check)],
)


router.include_router(sources_router)
router.include_router(builder_router)


class QueryFields(BaseModel):
    source_id: int
    category_id: Optional[int] = None
    report_title: str
    description: Optional[str] = None
    sql_text: str
    is_active: bool = True
    parameter_schema: list[DateParameterDefinition] = Field(default_factory=list)


class QuerySchema(QueryFields):
    @model_validator(mode="after")
    def validate_parameter_schema(self):
        names = {parameter.name for parameter in self.parameter_schema}
        if len(names) != len(self.parameter_schema):
            raise ValueError("نام پارامترهای تاریخ نباید تکراری باشد.")

        sql_names = sql_bind_names(self.sql_text)
        missing = sql_names - names
        unused = names - sql_names
        problems = []

        if missing:
            problems.append(
                "پارامترهای SQL بدون تعریف: "
                + ", ".join(f":{name}" for name in sorted(missing))
            )

        if unused:
            problems.append(
                "پارامترهای تعریف‌شده اما استفاده‌نشده در SQL: "
                + ", ".join(f":{name}" for name in sorted(unused))
            )

        if problems:
            raise ValueError("؛ ".join(problems))

        return self


class QueryResponse(QueryFields):
    model_config = ConfigDict(from_attributes=True)

    query_id: int


@router.get("", response_model=List[QueryResponse])
def list_queries(db: Session = Depends(get_db)):
    return (
        db.query(SysDashboardQuery)
        .order_by(SysDashboardQuery.query_id.desc())
        .all()
    )


@router.get("/{query_id}", response_model=QueryResponse)
def get_query(query_id: int, db: Session = Depends(get_db)):
    db_query = (
        db.query(SysDashboardQuery)
        .filter(SysDashboardQuery.query_id == query_id)
        .first()
    )
    if db_query is None:
        raise HTTPException(status_code=404, detail="کوئری پیدا نشد.")
    return db_query


def _read_columns(db, query, **execution_options):
    try:
        columns, _ = QueryExecutionService().execute_query(
            db, query, columns_only=True, **execution_options
        )
        return columns
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="خواندن ستون‌های کوئری امکان‌پذیر نیست.",
        ) from exc


@router.get("/{query_id}/columns", response_model=List[str])
def get_query_columns(query_id: int, db: Session = Depends(get_db)):
    query = get_query(query_id, db)
    if query.parameter_schema:
        raise HTTPException(
            status_code=422,
            detail="برای خواندن ستون‌های این کوئری، مقادیر نمونهٔ تاریخ را اعمال کنید.",
        )
    return _read_columns(db, query)


@router.post("/{query_id}/columns", response_model=List[str])
def preview_query_columns(
        query_id: int,
        payload: DateParameterRequest,
        db: Session = Depends(get_db),
):
    query = get_query(query_id, db)
    return _read_columns(db, query, parameters=payload.parameters)


def _validate_report_source(db: Session, query: QuerySchema) -> None:
    source = db.get(SysDataSource, query.source_id)
    if source is None:
        raise HTTPException(422, "منبع دادهٔ انتخاب‌شده پیدا نشد.")
    if source.source_kind == "DATABASE":
        return
    if source.source_kind != "HTTP_SERVICE":
        raise HTTPException(422, "نوع منبع داده یا سرویس انتخاب‌شده پشتیبانی نمی‌شود.")
    if query.parameter_schema:
        raise HTTPException(422, "پارامتر تاریخ برای این سرویس پشتیبانی نمی‌شود.")
    if not source.service_config:
        raise HTTPException(422, 'ابتدا تنظیمات اتصال سرویس را در منابع داده تکمیل کنید.')


@router.post("", response_model=QueryResponse)
def create_query(query: QuerySchema, db: Session = Depends(get_db)):
    _validate_report_source(db, query)
    db_query = SysDashboardQuery(**query.model_dump())
    try:
        db.add(db_query)
        db.commit()
        db.refresh(db_query)
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500, detail="خطا در ثبت کوئری."
        ) from exc
    return db_query


@router.put("/{query_id}", response_model=QueryResponse)
def update_query(
        query_id: int,
        query: QuerySchema,
        db: Session = Depends(get_db),
):
    db_query = get_query(query_id, db)
    _validate_report_source(db, query)
    for key, value in query.model_dump().items():
        setattr(db_query, key, value)

    try:
        db.commit()
        db.refresh(db_query)
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500, detail="خطا در به‌روزرسانی کوئری."
        ) from exc
    return db_query


@router.delete("/{query_id}")
def delete_query(query_id: int, db: Session = Depends(get_db)):
    db_query = get_query(query_id, db)
    try:
        db.delete(db_query)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500, detail="خطا در حذف کوئری."
        ) from exc
    return {"ok": True, "deleted_query_id": query_id}
