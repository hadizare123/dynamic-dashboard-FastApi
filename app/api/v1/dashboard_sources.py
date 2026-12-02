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
from app.services.datasource_secrets import encrypt_source_password, decrypt_source_password
from app.services.http_source import HttpSettings, fetch_http_report
from app.services.database_source import PORTS, DRIVERS, source_engine
from sqlalchemy import text


router = APIRouter()


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    source_id: int
    source_key: str
    display_name: str
    source_kind: Literal['DATABASE', 'HTTP_SERVICE']
    service_key: str | None = None
    db_type: str | None = None
    is_active: bool = True


class SourceDetails(SourceResponse):
    oracle_mode: str = 'service'
    service_config: dict | None = None
    has_credential: bool = False
    header_names: list[str] = Field(default_factory=list)
    host: str | None = None
    port: int | None = None
    database: str | None = None
    username: str | None = None


class SourceBaseWrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    source_key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50, pattern=r'^[A-Za-z][A-Za-z0-9_]*$')]
    is_active: bool = True

    @field_validator('display_name')
    @classmethod
    def valid_display_name(cls, value: str) -> str:
        if '\x00' in value:
            raise ValueError('ورودی حاوی نویسهٔ نامعتبر است.')
        value.encode('utf-8')
        return value


class ServiceSourceWrite(SourceBaseWrite):
    source_kind: Literal['HTTP_SERVICE']
    service_key: str = Field(default='http', pattern=r'^[a-z][a-z0-9_]{0,49}$')
    service_config: HttpSettings
    credential: SecretStr | None = Field(default=None, max_length=4096)
    headers: dict[str, SecretStr | None] = Field(default_factory=dict)

    @field_validator('headers')
    @classmethod
    def valid_headers(cls, values):
        if len(values) > 30:
            raise ValueError('Too many headers')
        for name, value in values.items():
            HttpSettings.validate_header(name)
            if name.lower() in {'authorization', 'proxy-authorization'}:
                raise ValueError('Use authentication fields')
            if value is not None:
                raw = value.get_secret_value()
                if len(raw) > 4096 or any(ord(c) < 32 or ord(c) > 126 for c in raw):
                    raise ValueError('Invalid header value')
        if len({n.lower() for n in values}) != len(values):
            raise ValueError('Duplicate header')
        return values

    @field_validator('credential')
    @classmethod
    def valid_credential(cls, value):
        if value is not None and any(ord(c) < 32 for c in value.get_secret_value()):
            raise ValueError('Invalid credential')
        return value


class SourceWrite(SourceBaseWrite):
    source_kind: Literal['DATABASE'] = 'DATABASE'
    db_type: Literal['postgresql', 'mssql', 'oracle']
    oracle_mode: Literal['service', 'sid'] = 'service'
    host: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=253)]
    port: int = Field(ge=1, le=65535)
    database: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=63, pattern=r'^[A-Za-z0-9_.-]+$')]
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: SecretStr | None = Field(default=None, min_length=1, max_length=255)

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

    @field_validator('username', 'password')
    @classmethod
    def valid_text(cls, value):
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if raw is not None:
            if '\x00' in raw:
                raise ValueError('ورودی حاوی نویسهٔ نامعتبر است.')
            raw.encode('utf-8')
        return value


async def read_source_body(request: Request) -> SourceWrite | ServiceSourceWrite:
    # Do not let default JSON/body validation echo credentials in error responses.
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8192:
            raise HTTPException(413, 'حجم درخواست بیشتر از حد مجاز است.')
        raw.extend(chunk)
    try:
        payload = json.loads(raw)
        if isinstance(payload, dict) and payload.get('source_kind') == 'HTTP_SERVICE':
            return ServiceSourceWrite.model_validate(payload)
        return SourceWrite.model_validate(payload)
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
        if url.get_backend_name() not in DRIVERS or not url.host or not (url.database or url.query.get('service_name')):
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
    service = payload.db_type == 'oracle' and payload.oracle_mode == 'service'
    return 'jdbc:' + URL.create(DRIVERS[payload.db_type], host=payload.host, port=payload.port,
        database=None if service else payload.database,
        query={'service_name': payload.database} if service else {}).render_as_string()


def _set_fields(source: SysDataSource, payload: SourceWrite | ServiceSourceWrite) -> None:
    source.source_key = payload.source_key
    source.display_name = payload.display_name
    source.source_kind = payload.source_kind
    source.is_active = payload.is_active
    if isinstance(payload, SourceWrite):
        source.db_type = payload.db_type
        source.username = payload.username
    else:
        source.service_key = payload.service_key


def _set_service(source, payload):
    previous = json.loads(decrypt_source_password(source.password_enc) or '{}') if source.password_enc else {}
    config = payload.service_config.model_dump()
    old = source.service_config or {}
    changed = any(old.get(key) != config.get(key) for key in ('url', 'auth_type', 'auth_username', 'auth_header'))
    credential = payload.credential.get_secret_value() if payload.credential is not None else previous.get('credential', '')
    if config['auth_type'] != 'none' and (not credential or (changed and payload.credential is None)):
        raise HTTPException(422, 'برای ثبت یا تغییر آدرس و احراز هویت سرویس، رمز یا توکن را دوباره وارد کنید.')
    headers = {}
    for name, value in payload.headers.items():
        if value is None:
            if changed or name not in previous.get('headers', {}):
                raise HTTPException(422, 'مقدار هدر را وارد کنید؛ پس از تغییر آدرس، هدرها باید دوباره وارد شوند.')
            headers[name] = previous['headers'][name]
        else:
            headers[name] = value.get_secret_value()
    try:
        source.password_enc = encrypt_source_password(json.dumps({'credential': credential if config['auth_type'] != 'none' else '', 'headers': headers}))
    except ValueError:
        raise HTTPException(503, 'کلید رمزنگاری منابع داده تنظیم نشده است.') from None
    source.service_config = config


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
    details = SourceResponse.model_validate(source).model_dump()
    if source.source_kind == 'HTTP_SERVICE':
        secret = json.loads(decrypt_source_password(source.password_enc) or '{}') if source.password_enc else {}
        return SourceDetails(**details, service_config=source.service_config,
                             has_credential=bool(secret.get('credential')), header_names=list(secret.get('headers', {})))
    url = _source_url(source)
    return SourceDetails(**details, host=url.host, port=url.port or PORTS[url.get_backend_name()],
                         database=url.query.get('service_name') or url.database, username=source.username or '',
                         oracle_mode='service' if url.query.get('service_name') else 'sid')


SourcePayload = Annotated[SourceWrite | ServiceSourceWrite, Depends(read_source_body)]


@router.post('/sources', status_code=201, response_model=SourceResponse)
def create_source(payload: SourcePayload, db: Session = Depends(get_db)):
    source = SysDataSource(pool_min_idle=2, pool_max_size=10, created_at=func.now())
    if isinstance(payload, SourceWrite):
        source.jdbc_url = _new_url(payload)
        source.password_enc = _encrypt(payload)
    else:
        _set_service(source, payload)
    _set_fields(source, payload)
    return _save(db, source)


@router.put('/sources/{source_id}', response_model=SourceResponse)
def update_source(source_id: int, payload: SourcePayload, db: Session = Depends(get_db)):
    source = _get_source(db, source_id, locked=True)
    if source.source_kind != payload.source_kind:
        raise HTTPException(409, 'نوع دیتاسورس قابل تغییر نیست؛ یک منبع جدید بسازید.')
    if isinstance(payload, ServiceSourceWrite):
        _set_service(source, payload)
        _set_fields(source, payload)
        return _save(db, source)
    url = _source_url(source)
    if url.get_backend_name() != payload.db_type:
        raise HTTPException(409, 'برای تغییر نوع دیتابیس، منبع جدید بسازید.')
    changed_address = (url.host, url.port or PORTS[payload.db_type], url.query.get('service_name') or url.database,
                       bool(url.query.get('service_name'))) != (payload.host, payload.port, payload.database,
                       payload.db_type == 'oracle' and payload.oracle_mode == 'service')
    if (changed_address or source.username != payload.username) and payload.password is None:
        raise HTTPException(422, 'برای تغییر مقصد اتصال یا نام کاربری، رمز جدید را وارد کنید.')
    if changed_address:
        # Keep TLS settings, but do not let legacy URL options override the new destination.
        tls_options = {key: value for key, value in url.query.items()
                       if key in {'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'sslcrl', 'sslcrldir'}}
        updated = make_url(_new_url(payload).removeprefix('jdbc:')).update_query_dict(tls_options)
        source.jdbc_url = 'jdbc:' + updated.render_as_string()
    if payload.password is not None:
        source.password_enc = _encrypt(payload)
    _set_fields(source, payload)
    return _save(db, source)


@router.post('/sources/{source_id}/test')
def test_source(source_id: int, db: Session = Depends(get_db)):
    source = _get_source(db, source_id)
    if source.source_kind == 'DATABASE':
        engine = None
        try:
            engine = source_engine(source)
            with engine.connect() as connection:
                connection.execute(text('SELECT 1 FROM DUAL' if engine.dialect.name == 'oracle' else 'SELECT 1'))
            return {'ok': True, 'columns': [], 'row_count': 0, 'kind': 'DATABASE'}
        except Exception:
            raise HTTPException(422, 'اتصال دیتابیس ناموفق بود؛ آدرس، پورت، نام دیتابیس یا سرویس و اطلاعات ورود را بررسی کنید.') from None
        finally:
            if engine is not None:
                engine.dispose()
    if source.source_kind != 'HTTP_SERVICE' or not source.service_config:
        raise HTTPException(422, 'ابتدا تنظیمات سرویس را ذخیره کنید.')
    try:
        columns, rows = fetch_http_report(source)
        return {'ok': True, 'columns': columns, 'row_count': len(rows)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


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
