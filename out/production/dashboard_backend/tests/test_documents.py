from pathlib import Path
from types import SimpleNamespace
from fastapi.testclient import TestClient
from main import app
from app.api.v1.auth import current_user


def test_archive_requires_login():
    with TestClient(app) as client:
        for endpoint in ['tree','file?path=test.pdf','thumbnail?path=test.pdf']:
            assert client.get('/api/documents/'+endpoint).status_code == 401


def test_archive_files_and_traversal(tmp_path,monkeypatch):
    import pymupdf
    from PIL import Image
    monkeypatch.setattr('app.modules.documents.service.archive_root', lambda: tmp_path)
    folder=tmp_path/'0000000001_نمونه'/'تحصیلات'
    folder.mkdir(parents=True)
    Image.new('RGB',(600,800),'white').save(folder/'sample.jpg')
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40,40),'TEST DOCUMENT')
        doc.save(folder/'sample.pdf')
    (folder/'secret.txt').write_text('not exposed')
    app.dependency_overrides[current_user]=lambda:SimpleNamespace(user_id=1)
    try:
        with TestClient(app) as client:
            tree=client.get('/api/documents/tree')
            assert tree.status_code==200
            person=tree.json()['nodes'][0]
            assert person['children']==[]
            branch=client.get('/api/documents/tree',params={'path':person['path']})
            files=branch.json()['nodes'][0]['children']
            assert len(files)==2
            for file in files:
                response=client.get('/api/documents/file',params={'path':file['path']})
                assert response.status_code==200
                assert response.headers['cache-control']=='no-store'
                thumb=client.get('/api/documents/thumbnail',params={'path':file['path']})
                assert thumb.status_code==200 and thumb.content.startswith(b'\x89PNG')
            for path in ['../main.py',str(Path('D:/dashboard_backend/main.py')),files[0]['path'].replace('sample.jpg','secret.txt')]:
                assert client.get('/api/documents/file',params={'path':path}).status_code==404
    finally:
        app.dependency_overrides.clear()


def test_personnel_pagination_and_search(tmp_path, monkeypatch):
    monkeypatch.setattr('app.modules.documents.service.archive_root', lambda: tmp_path)
    for i in range(103):
        (tmp_path / f'{i:010d}_نمونه').mkdir()
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(user_id=1)
    try:
        with TestClient(app) as client:
            first = client.get('/api/documents/tree').json()
            last = client.get('/api/documents/tree?page=3').json()
            assert first['total'] == 103 and first['pages'] == 3
            assert len(first['nodes']) == 50 and len(last['nodes']) == 3
            assert not set(n['path'] for n in first['nodes']) & set(n['path'] for n in last['nodes'])
            found = client.get('/api/documents/tree', params={'search':'۰۰۰۰۰۰۰۱۰۲'}).json()
            assert found['total'] == 1
            assert found['nodes'][0]['name'].startswith('0000000102')
            assert client.get('/api/documents/tree?page=999').json()['page'] == 3
            assert client.get('/api/documents/tree?page=0').status_code == 422
            assert client.get('/api/documents/tree?page_size=101').status_code == 422
            assert client.get('/api/documents/tree', params={'path':'../'}).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_hundred_thousand_personnel_without_descending(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from fastapi import Response
    from app.modules.documents import service
    monkeypatch.setattr('app.modules.documents.service.archive_root', lambda: tmp_path)
    entries = (SimpleNamespace(name=f'{i:010d}', path=str(tmp_path / str(i)),
                is_symlink=lambda:False, is_dir=lambda **kw:True) for i in range(100000))
    monkeypatch.setattr(service.os, 'scandir', lambda _:nullcontext(entries))
    monkeypatch.setattr(Path, 'is_junction', lambda _:False)
    def forbid_descending(_):
        raise AssertionError('Personnel folders must not be scanned for root listing')
    monkeypatch.setattr(Path, 'iterdir', forbid_descending)
    result = service.tree(Response(), page=2000)
    assert result['total'] == 100000 and result['pages'] == 2000
    assert len(result['nodes']) == 50
    assert result['nodes'][0]['name'] == '0000099950'
    assert all(node['children'] == [] for node in result['nodes'])
