from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from app.services.datasource_secrets import decrypt_source_password

PORTS = {'postgresql': 5432, 'mssql': 1433, 'oracle': 1521}
DRIVERS = {'postgresql': 'postgresql', 'mssql': 'mssql+pymssql', 'oracle': 'oracle+oracledb'}


def source_engine(source, timeout=15):
    url = make_url(source.jdbc_url.removeprefix('jdbc:'))
    kind = url.get_backend_name()
    if kind not in DRIVERS:
        raise ValueError('نوع دیتابیس پشتیبانی نمی‌شود.')
    url = url.set(username=source.username, password=decrypt_source_password(source.password_enc))
    options = {}
    if kind == 'mssql':
        options = {'login_timeout': timeout, 'timeout': timeout, 'charset': 'UTF-8'}
    elif kind == 'oracle':
        options = {'tcp_connect_timeout': timeout}
    else:
        options = {'connect_timeout': timeout}
    try:
        engine = create_engine(url, connect_args=options, hide_parameters=True, pool_pre_ping=True)
    except ImportError:
        raise ValueError('درایور این دیتابیس نصب نیست؛ وابستگی‌های بک‌اند را نصب کنید.') from None
    if kind == 'oracle':
        @event.listens_for(engine, 'connect')
        def set_timeout(connection, record):
            connection.call_timeout = timeout * 1000
    return engine
