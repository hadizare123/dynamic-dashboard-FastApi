from types import SimpleNamespace
import pytest
from sqlalchemy.engine import make_url
from app.api.v1.dashboard_sources import SourceWrite, _new_url
from app.services.database_source import source_engine


@pytest.mark.parametrize('kind,port,mode,driver', [
    ('postgresql',5432,'service','postgresql'),
    ('mssql',1433,'service','mssql+pymssql'),
    ('oracle',1521,'service','oracle+oracledb'),
    ('oracle',1521,'sid','oracle+oracledb'),
])
def test_connection_configuration(kind,port,mode,driver):
    payload=SourceWrite(display_name='Test',source_key='test',db_type=kind,
        host='localhost',port=port,database='reporting',username='reader',oracle_mode=mode)
    url=_new_url(payload)
    parsed=make_url(url.removeprefix('jdbc:'))
    assert parsed.drivername == driver
    if kind == 'oracle' and mode == 'service':
        assert parsed.query['service_name'] == 'reporting' and parsed.database is None
    else:
        assert parsed.database == 'reporting'
    engine=source_engine(SimpleNamespace(jdbc_url=url,username='reader',password_enc='test-only'))
    try:
        assert engine.dialect.name == kind
        assert engine.url.username == 'reader'
        args,kwargs=engine.dialect.create_connect_args(engine.url)
        if kind == 'oracle': assert 'reporting' in kwargs['dsn']
    finally:
        engine.dispose()
