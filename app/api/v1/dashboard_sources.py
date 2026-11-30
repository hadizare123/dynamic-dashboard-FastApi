from ipaddress import ip_address
import json
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, ValidationError, field_validator
from sqlalchemy import func
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.models.dashboard_meta import SysDashboardQuery
from app.models.sys_data_source import SysDataSource
from app.services.datasource_secrets import encrypt_source_password


router = APIRouter()


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    source_id: int
    source_key: str
    display_name: str
    db_type: str | None = None
    is_active: bool = True


class SourceDetails(SourceResponse):
    host: str
    port: int
    database: str
    username: str


class SourceWrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    source_key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50, pattern=r'^[A-Za-z][A-Za-z0-9_]*$')]
    db_type: Literal['postgresql']
    host: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=253)]
    port: int = Field(ge=1, le=65535)
    database: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=63, pattern=r'^[A-Za-z0-9_.-]+$')]
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: SecretStr | None = Field(default=None, min_length=1, max_length=255)
    is_active: bool = True

    @field_validator('db_type', mode='before')
    @classmethod
    def normalize_db_type(cls, value: object) -> object:
        # Legacy records can return POSTGRESQL to the edit form.
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator('host')
    @classmethod
    def valid_host(cls, value: str) -> str:
        candidate = value[1:-1] if value.startswith('[') and value.endswith(']') else value
        try:
            if '%' not in candidate:
                return str(ip_address(candidate))
        except ValueError:
            pass
        labels = value.removesuffix('.').split('.')
        if not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in labels):
            raise ValueError('میزبان باید نام DNS یا آدرس IP باشد.')
        return value.lower()

    @field_validator('display_name', 'username', 'password')
    @classmethod
    def valid_text(cls, value):
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if raw is not None:
            if '\x00' in raw:
                raise ValueError('ورودی حاوی نویسهٔ نامعتبر است.')
            raw.encode('utf-8')
        return value


async def read_source_body(request: Request) -> SourceWrite:
    # Do not let default JSON/body validation echo credentials in error responses.
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8192:
            raise HTTPException(413, 'حجم درخواست بیشتر از حد مجاز است.')
        raw.extend(chunk)
    try:
        return SourceWrite.model_validate(json.loads(raw))
    except (ValueError, ValidationError, RecursionError):
        raise HTTPException(422, 'اطلاعات اتصال معتبر نیست.') from None


def _get_source(db: Session, source_id: int, *, locked: bool = False) -> SysDataSource:
    query = db.query(SysDataSource).filter(SysDataSource.source_id == source_id)
    if locked:
        query = query.with_for_update()
    source = query.one_or_none()
    if source is None:
        raise HTTPException(404, 'منبع داده پیدا نشد.')
    return source


def _source_url(source: SysDataSource) -> URL:
    try:
        url = make_url(source.jdbc_url.removeprefix('jdbc:'))
        if url.get_backend_name() != 'postgresql' or not url.host or not url.database:
            raise ValueError()
        return url
    except (ArgumentError, ValueError, AttributeError):
        raise HTTPException(422, 'آدرس فعلی منبع داده قابل ویرایش نیست.') from None


def _encrypt(payload: SourceWrite) -> str:
    if payload.password is None:
        raise HTTPException(422, 'برای ثبت منبع، رمز عبور را وارد کنید.')
    try:
        return encrypt_source_password(payload.password.get_secret_value())
    except ValueError:
        raise HTTPException(503, 'سرویس رمزنگاری منابع داده تنظیم نشده است.') from None


def _new_url(payload: SourceWrite) -> str:
    return 'jdbc:' + URL.create('postgresql', host=payload.host, port=payload.port, database=payload.database).render_as_string()


def _set_fields(source: SysDataSource, payload: SourceWrite) -> None:
    source.source_key = payload.source_key
    source.display_name = payload.display_name
    source.db_type = payload.db_type
    source.username = payload.username
    source.is_active = payload.is_active


def _save(db: Session, source: SysDataSource) -> SourceResponse:
    try:
        db.add(source)
        db.flush()
        db.refresh(source)
        response = SourceResponse.model_validate(source)
        db.commit()
        return response
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, 'pgcode', None) == '23505' or getattr(exc.orig, 'sqlstate', None) == '23505':
            raise HTTPException(409, 'این کلید منبع داده قبلاً ثبت شده است.') from None
        raise HTTPException(500, 'ذخیرهٔ منبع داده ناموفق بود.') from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(500, 'ذخیرهٔ منبع داده ناموفق بود.') from None


@router.get('/sources', response_model=list[SourceResponse])
def get_sources(include_inactive: bool = False, db: Session = Depends(get_db)):
    query = db.query(SysDataSource)
    if not include_inactive:
        query = query.filter(SysDataSource.is_active.is_(True))
    return query.order_by(SysDataSource.source_id.desc()).all()


@router.get('/sources/{source_id}', response_model=SourceDetails)
def get_source(source_id: int, db: Session = Depends(get_db)):
    source = _get_source(db, source_id)
    url = _source_url(source)
    return SourceDetails(**SourceResponse.model_validate(source).model_dump(), host=url.host,
                         port=url.port or 5432, database=url.database, username=source.username or '')


@router.post('/sources', status_code=201, response_model=SourceResponse)
def create_source(payload: Annotated[SourceWrite, Depends(read_source_body)], db: Session = Depends(get_db)):
    source = SysDataSource(jdbc_url=_new_url(payload), password_enc=_encrypt(payload),
                           pool_min_idle=2, pool_max_size=10, created_at=func.now())
    _set_fields(source, payload)
    return _save(db, source)


@router.put('/sources/{source_id}', response_model=SourceResponse)
def update_source(source_id: int, payload: Annotated[SourceWrite, Depends(read_source_body)], db: Session = Depends(get_db)):
    source = _get_source(db, source_id, locked=True)
    url = _source_url(source)
    changed_address = (url.host, url.port or 5432, url.database) != (payload.host, payload.port, payload.database)
    if (changed_address or source.username != payload.username) and payload.password is None:
        raise HTTPException(422, 'برای تغییر مقصد اتصال یا نام کاربری، رمز جدید را وارد کنید.')
    if changed_address:
        # Keep TLS settings, but do not let legacy URL options override the new destination.
        tls_options = {key: value for key, value in url.query.items()
                       if key in {'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'sslcrl', 'sslcrldir'}}
        updated = URL.create(url.drivername, host=payload.host, port=payload.port,
                             database=payload.database, query=tls_options)
        source.jdbc_url = 'jdbc:' + updated.render_as_string()
    if payload.password is not None:
        source.password_enc = _encrypt(payload)
    _set_fields(source, payload)
    return _save(db, source)


@router.delete('/sources/{source_id}')
def delete_source(source_id: int, db: Session = Depends(get_db)):
    try:
        source = _get_source(db, source_id, locked=True)
        in_use = db.query(SysDashboardQuery.query_id).filter(SysDashboardQuery.source_id == source_id).first()
        if in_use:
            raise HTTPException(409, 'این منبع داده در یک یا چند کوئری استفاده می‌شود.')
        db.delete(source)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, 'pgcode', None) == '23503' or getattr(exc.orig, 'sqlstate', None) == '23503':
            raise HTTPException(409, 'این منبع داده در حال استفاده است.') from None
        raise HTTPException(500, 'حذف منبع داده ناموفق بود.') from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(500, 'حذف منبع داده ناموفق بود.') from None
    return {'ok': True, 'deleted_source_id': source_id}