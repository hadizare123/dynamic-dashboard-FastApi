"""Configurable JSON reporting services. Credentials never go to the browser."""
import base64
import json
import re
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal
from app.services.datasource_secrets import decrypt_source_password


class HttpSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    url: str = Field(min_length=8, max_length=2048)
    method: Literal['GET', 'POST'] = 'GET'
    auth_type: Literal['none', 'bearer', 'basic', 'api_key'] = 'none'
    auth_username: str = Field(default='', max_length=150)
    auth_header: str = 'X-API-Key'
    data_path: str = Field(default='data', max_length=200)
    columns_path: str = Field(default='columns', max_length=200)
    timeout: int = Field(default=15, ge=1, le=60)
    body: dict | None = None

    @field_validator('url')
    @classmethod
    def validate_url(cls, value):
        value = value.strip()
        parsed = urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError('Invalid HTTP URL')
        if any(ord(c) < 33 for c in value):
            raise ValueError('Invalid URL characters')
        parsed.port
        return value

    @field_validator('auth_header')
    @classmethod
    def validate_header(cls, value):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value) or value.lower() in {'host','content-length','connection','transfer-encoding','cookie'}:
            raise ValueError('Invalid authentication header')
        return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _path(value, path):
    for part in path.split('.') if path else []:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def fetch_http_report(source):
    config = HttpSettings.model_validate(source.service_config or {})
    secret = json.loads(decrypt_source_password(source.password_enc) or '{}')
    headers = dict(secret.get('headers', {}))
    headers['Accept'] = 'application/json'
    token = secret.get('credential', '')
    if config.auth_type != 'none' and not token:
        raise ValueError('اطلاعات احراز هویت سرویس را در منابع داده وارد کنید.')
    if config.auth_type == 'bearer':
        headers['Authorization'] = 'Bearer ' + token
    elif config.auth_type == 'basic':
        encoded = base64.b64encode((config.auth_username + ':' + token).encode()).decode()
        headers['Authorization'] = 'Basic ' + encoded
    elif config.auth_type == 'api_key':
        headers[config.auth_header] = token
    body = None
    if config.method == 'POST':
        headers['Content-Type'] = 'application/json'
        body = json.dumps(config.body or {}, allow_nan=False).encode()
    request = Request(config.url, data=body, headers=headers, method=config.method)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=config.timeout) as response:
            raw = response.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError('پاسخ سرویس بیشتر از ۵ مگابایت است.')
        report = json.loads(raw)
        if isinstance(report, dict) and report.get('truncated') is True:
            raise ValueError('پاسخ سرویس ناقص است؛ گزارش نمایش داده نشد.')
        rows = _path(report, config.data_path)
        if not isinstance(rows, list) or len(rows) > 50000 or any(not isinstance(row, dict) for row in rows):
            raise ValueError('مسیر ردیف‌ها باید به آرایه‌ای از رکوردهای JSON اشاره کند (حداکثر ۵۰۰۰۰ ردیف).')
        columns = _path(report, config.columns_path) if config.columns_path else None
        if columns is None:
            columns = list(dict.fromkeys(key for row in rows for key in row))
        if not isinstance(columns, list) or len(columns) > 100 or any(not isinstance(c,str) or not c for c in columns) or len(set(columns)) != len(columns):
            raise ValueError('ستون‌های پاسخ سرویس معتبر نیستند.')
        json.dumps(rows, allow_nan=False)
        return columns, [{key: row.get(key) for key in columns} for row in rows]
    except HTTPError as exc:
        raise ValueError(f'سرویس پاسخ HTTP {exc.code} داد؛ آدرس و احراز هویت را بررسی کنید.') from None
    except (URLError, OSError):
        raise ValueError('ارتباط با سرویس برقرار نشد یا زمان پاسخ تمام شد.') from None
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError('پاسخ سرویس JSON معتبر نیست.') from None
