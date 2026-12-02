"""Backend-only client for the local sales reporting service."""

import json
import os
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SALES_ENDPOINT = 'http://127.0.0.1:8011/v1/sales'
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_COLUMNS = 100
MAX_ROWS = 500


class SalesSourceError(RuntimeError):
    """Safe error to report to the dashboard without upstream details."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _reject_constant(value):
    raise ValueError('Non-finite JSON number')


def _parse_report(raw):
    report = json.loads(raw, parse_constant=_reject_constant)
    if not isinstance(report, dict):
        raise ValueError('Expected a report object')
    columns = report.get('columns')
    rows = report.get('data')
    truncated = report.get('truncated')
    if (not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS
            or not all(isinstance(column, str) and 0 < len(column) <= 150 for column in columns)
            or len(set(columns)) != len(columns)
            or not isinstance(rows, list) or len(rows) > MAX_ROWS
            or not isinstance(truncated, bool)):
        raise ValueError('Invalid report shape')
    expected = set(columns)
    if any(not isinstance(row, dict) or row.keys() != expected for row in rows):
        raise ValueError('Unexpected report columns')
    # Reject numeric overflow in nested JSON cells, too.
    json.dumps(rows, allow_nan=False)
    return columns, rows, truncated


def fetch_sales_report():
    """Return (columns, rows, truncated), keeping the token in the backend."""
    token = os.getenv('SALES_API_TOKEN', '')
    if not token or not all(33 <= ord(char) <= 126 for char in token):
        raise SalesSourceError('توکن سرویس فروش در بک‌اند تنظیم نشده یا معتبر نیست.')
    request = Request(SALES_ENDPOINT, headers={
        'Authorization': f'Bearer {token}',
        'Accept': 'application/json',
    })
    # The endpoint is fixed, proxies are bypassed, and the token never follows a redirect.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=8) as response:
            if response.status != 200 or response.headers.get_content_type() != 'application/json':
                raise ValueError('Unexpected report response')
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise SalesSourceError('پاسخ سرویس فروش بیشتر از حد مجاز است.')
        return _parse_report(raw)
    except (OSError, HTTPException):
        raise SalesSourceError('ارتباط با سرویس فروش برقرار نشد یا درخواست پذیرفته نشد.') from None
    except (ValueError, RecursionError):
        raise SalesSourceError('پاسخ سرویس فروش ساختار معتبری ندارد.') from None