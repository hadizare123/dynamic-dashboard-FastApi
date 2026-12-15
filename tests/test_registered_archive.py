from types import SimpleNamespace

import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.pool import StaticPool

from app.api.v1.auth import current_user
from app.modules.documents import registered_archive
from app.modules.documents.categories import categories
from app.modules.documents.pdf_approval import archive_files
from main import app


def test_registered_personnel_tree_and_file_access(tmp_path, monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    archive_files.create(engine)
    categories.create(engine)
    folder = tmp_path / 'physical'
    folder.mkdir()
    target = folder / 'test.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.save(target)
    (folder / 'unregistered.pdf').write_bytes(target.read_bytes())
    with engine.begin() as conn:
        conn.execute(insert(categories).values(category_id=1, title='تحصیلات', code='education', icon_key='education-degree'))
        conn.execute(insert(archive_files), [
            {'personnel_number': '001', 'file_path': str(target), 'tag_code': 'education'},
            {'personnel_number': '002', 'file_path': str(tmp_path.parent / 'outside.pdf'), 'tag_code': 'education'},
        ])
    monkeypatch.setattr(registered_archive, 'archive_engine', engine)
    monkeypatch.setattr(registered_archive, 'archive_root', lambda: tmp_path)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(user_id=1)
    try:
        with TestClient(app) as client:
            first = client.get('/api/documents/tree', params={'page_size': 1}).json()
            assert first['total'] == 2 and first['pages'] == 2
            assert first['nodes'][0]['name'] == '001'
            assert client.get('/api/documents/tree', params={'search': '۰۰۱'}).json()['total'] == 1
            branch = client.get('/api/documents/tree', params={'path': '001'}).json()['nodes']
            assert len(branch) == 1 and branch[0]['name'] == 'تحصیلات'
            assert len(branch[0]['children']) == 1
            path = branch[0]['children'][0]['path']
            assert client.get('/api/documents/file', params={'path': path}).content.startswith(b'%PDF-')
            assert client.get('/api/documents/thumbnail', params={'path': path}).content.startswith(b'\x89PNG')
            assert client.get('/api/documents/file', params={'path': path.replace('001/', '002/')}).status_code == 404
            outside = client.get('/api/documents/tree', params={'path': '002'}).json()['nodes'][0]['children'][0]['path']
            assert client.get('/api/documents/file', params={'path': outside}).status_code == 404
            target.unlink()
            assert client.get('/api/documents/file', params={'path': path}).status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
