import json
from types import SimpleNamespace
from io import BytesIO
from urllib.error import HTTPError

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from app.services import http_source
from app.services.datasource_secrets import decrypt_source_password
from app.api.v1.dashboard_sources import ServiceSourceWrite, _set_service


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setenv('DASHBOARD_DATASOURCE_KEY', Fernet.generate_key().decode())
    result = SimpleNamespace(service_config=None, password_enc=None)
    _set_service(result, payload(credential='private-token', headers={'X-Tenant': 'private-tenant'}))
    return result


def payload(**changes):
    values = dict(source_kind='HTTP_SERVICE', display_name='Test', source_key='test',
                  service_config={'url':'http://localhost:8011/v1/sales','auth_type':'bearer'},
                  headers={})
    values.update(changes)
    return ServiceSourceWrite.model_validate(values)


def test_secrets_encrypted_and_preserved(source):
    assert 'private-token' not in source.password_enc
    _set_service(source, payload(headers={'X-Tenant':None}))
    secret = json.loads(decrypt_source_password(source.password_enc))
    assert secret == {'credential':'private-token','headers':{'X-Tenant':'private-tenant'}}
    _set_service(source, payload(credential='replacement', headers={}))
    assert json.loads(decrypt_source_password(source.password_enc)) == {'credential':'replacement','headers':{}}


def test_new_destination_requires_new_credentials(source):
    with pytest.raises(HTTPException) as error:
        _set_service(source, payload(service_config={'url':'https://example.com/api','auth_type':'bearer'}))
    assert error.value.status_code == 422


def test_nested_response_and_post(source, monkeypatch):
    source.service_config.update(method='POST',body={'limit':3},data_path='result.items',columns_path='')
    def open_request(request, timeout):
        assert request.method == 'POST'
        assert json.loads(request.data) == {'limit':3}
        assert request.get_header('Authorization') == 'Bearer private-token'
        assert request.get_header('X-tenant') == 'private-tenant'
        return BytesIO(json.dumps({'result':{'items':[{'name':'تهران','value':3},{'name':'شیراز'}]}}).encode())
    monkeypatch.setattr(http_source,'build_opener',lambda *args:SimpleNamespace(open=open_request))
    columns, rows = http_source.fetch_http_report(source)
    assert columns == ['name','value']
    assert rows[1]['value'] is None


@pytest.mark.parametrize('report', [{'data':[], 'truncated':True}, {'data':'invalid'}, {'data':[], 'columns':['a','a']}])
def test_reject_invalid_response(source,monkeypatch,report):
    monkeypatch.setattr(http_source,'build_opener',lambda *args:SimpleNamespace(open=lambda *a,**kw:BytesIO(json.dumps(report).encode())))
    with pytest.raises(ValueError): http_source.fetch_http_report(source)


def test_upstream_error_does_not_leak_secrets(source,monkeypatch):
    def fail(*args,**kwargs):
        raise HTTPError('http://example.com',401,'private-token',{},None)
    monkeypatch.setattr(http_source,'build_opener',lambda *args:SimpleNamespace(open=fail))
    with pytest.raises(ValueError) as error: http_source.fetch_http_report(source)
    assert '401' in str(error.value) and 'private-token' not in str(error.value)


@pytest.mark.parametrize('url',['file:///etc/passwd','http://user:password@example.com','http://example.com\r\nHost: other'])
def test_invalid_urls(url):
    with pytest.raises(ValueError): http_source.HttpSettings(url=url)


def test_source_api_roundtrip(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session
    from main import app
    from app.Directory.database import engine, get_db
    from app.api.v1.auth import current_user
    from app.models.auth import User
    from app.models.sys_data_source import SysDataSource
    import secrets
    monkeypatch.setenv('DASHBOARD_DATASOURCE_KEY', Fernet.generate_key().decode())
    with engine.connect() as connection:
        transaction = connection.begin()
        db = Session(bind=connection, join_transaction_mode='create_savepoint')
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[current_user] = lambda: User(user_id=-1, is_admin=True, is_active=True)
        try:
            with TestClient(app) as client:
                path = '/api/admin/dashboard/queries/sources'
                data = {'source_kind':'HTTP_SERVICE','source_key':'test_'+secrets.token_hex(6),
                        'display_name':'Dynamic API','service_config':{'url':'http://localhost:8011/v1/sales','auth_type':'bearer'},
                        'credential':'private-token','headers':{'X-Tenant':'private-tenant'}}
                headers = {'X-Dashboard-CSRF':'1'}
                response = client.post(path,json=data,headers=headers)
                assert response.status_code == 201, response.text
                source_id = response.json()['source_id']
                details = client.get(f'{path}/{source_id}')
                assert details.status_code == 200
                assert details.json()['has_credential'] is True
                assert details.json()['header_names'] == ['X-Tenant']
                assert 'private-token' not in details.text and 'private-tenant' not in details.text
                data.pop('credential')
                data['headers'] = {'X-Tenant':None}
                data['display_name'] = 'Edited'
                response = client.put(f'{path}/{source_id}',json=data,headers=headers)
                assert response.status_code == 200, response.text
                stored = db.get(SysDataSource,source_id)
                assert json.loads(decrypt_source_password(stored.password_enc))['credential'] == 'private-token'
        finally:
            app.dependency_overrides.clear()
            db.close()
            transaction.rollback()
