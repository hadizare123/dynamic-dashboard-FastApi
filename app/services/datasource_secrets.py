"""Reversible encryption for reporting database credentials (not login passwords)."""
import os

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = 'fernet:v1:'


def _cipher() -> Fernet:
    try:
        return Fernet(os.environ.get('DASHBOARD_DATASOURCE_KEY', '').encode('ascii'))
    except (ValueError, TypeError, UnicodeError):
        raise ValueError('کلید رمزنگاری منابع داده تنظیم نشده یا نامعتبر است.') from None


def encrypt_source_password(password: str) -> str:
    return _PREFIX + _cipher().encrypt(password.encode('utf-8')).decode('ascii')


def decrypt_source_password(stored: str | None) -> str | None:
    if stored is None or not stored.startswith(_PREFIX):
        # Compatibility for rows created before credential encryption was introduced.
        return stored
    try:
        return _cipher().decrypt(stored[len(_PREFIX):].encode('ascii')).decode('utf-8')
    except (InvalidToken, UnicodeError):
        raise ValueError('رمز منبع داده با کلید فعلی قابل بازیابی نیست.') from None