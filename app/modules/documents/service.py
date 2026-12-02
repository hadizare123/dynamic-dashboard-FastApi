"""Read-only personnel archive, confined to a configured directory."""
import io
import os
from pathlib import Path
from fastapi import HTTPException, Response
from fastapi.responses import FileResponse

EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png'}


def archive_root():
    return Path(os.getenv('DOCUMENT_ARCHIVE_ROOT', str(Path(__file__).resolve().parents[3] / 'archive_demo'))).resolve()


def archive_path(relative):
    root = archive_root()
    candidate = root / relative
    # Reject links/junctions at every level, including paths pointing outside the root.
    try:
        parts = candidate.relative_to(root).parts
        current = root
        for part in parts:
            current = current / part
            if part == '..' or current.is_symlink() or current.is_junction():
                raise ValueError()
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root) or not resolved.exists():
            raise ValueError()
    except (ValueError, OSError):
        raise HTTPException(404, 'مسیر سند پیدا نشد.') from None
    return resolved


def tree(response: Response, page=1, page_size=50, search="", path="") :
    response.headers['Cache-Control'] = 'no-store'
    root = archive_root()
    count = 0
    def scan(folder, depth=0):
        nonlocal count
        nodes = []
        if depth > 12:
            return nodes
        for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name)):
            if item.is_symlink() or item.is_junction() or item.name.startswith('.'):
                continue
            if not item.is_dir() and item.suffix.lower() not in EXTENSIONS:
                continue
            count += 1
            if count > 20000:
                raise HTTPException(413, 'تعداد فایل‌های بایگانی برای این نسخه بیش از حد مجاز است.')
            node = {'name':item.name,'path':item.relative_to(root).as_posix(),'kind':'folder' if item.is_dir() else 'file'}
            if item.is_dir():
                node['children'] = scan(item,depth+1)
            else:
                node.update(extension=item.suffix.lower()[1:],size=item.stat().st_size)
            nodes.append(node)
        return nodes
    def normalized(value):
        return value.casefold().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك', '01234567890123456789یک'))

    if not root.is_dir():
        return {'nodes': [], 'demo': root.name == 'archive_demo', 'total': 0, 'page': 1, 'pages': 1}
    try:
        if path:
            folder = archive_path(path)
            if not folder.is_dir():
                raise HTTPException(404, 'Folder not found')
            return {'nodes': scan(folder), 'demo': root.name == 'archive_demo'}
        # List only personnel directories; never traverse their contents here.
        needle = normalized(search.strip())
        with os.scandir(root) as entries:
            names = [entry.name for entry in entries
                     if not entry.name.startswith('.') and not entry.is_symlink()
                     and entry.is_dir(follow_symlinks=False)
                     and not Path(entry.path).is_junction()
                     and (not needle or needle in normalized(entry.name))]
        names.sort()
        total = len(names)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        nodes = [{'name': name, 'path': name, 'kind': 'folder', 'children': [], 'loaded': False}
                 for name in names[(page - 1) * page_size:page * page_size]]
        return {'nodes': nodes, 'demo': root.name == 'archive_demo',
                'total': total, 'page': page, 'pages': pages}
    except OSError:
        raise HTTPException(503, 'خواندن پوشه بایگانی ممکن نیست.') from None



def document(relative):
    path = archive_path(relative)
    if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise HTTPException(404, 'سند پشتیبانی‌شده پیدا نشد.')
    return path


def file(path: str):
    target = document(path)
    return FileResponse(target, filename=target.name, content_disposition_type='inline',
                        headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


def thumbnail(path: str):
    target = document(path)
    if target.stat().st_size > 50*1024*1024:
        raise HTTPException(413, 'حجم فایل برای پیش‌نمایش بیش از حد مجاز است.')
    try:
        if target.suffix.lower() == '.pdf':
            import pymupdf as fitz
            with fitz.open(target) as doc:
                page = doc[0]
                scale = min(320 / max(page.rect.width, page.rect.height), 1)
                raw = page.get_pixmap(matrix=fitz.Matrix(scale,scale), alpha=False).tobytes('png')
        else:
            from PIL import Image, ImageOps
            with Image.open(target) as original:
                image = ImageOps.exif_transpose(original)
                image.thumbnail((320,320))
                buffer = io.BytesIO()
                image.convert('RGB').save(buffer,format='PNG')
                raw = buffer.getvalue()
        return Response(raw,media_type='image/png',headers={'Cache-Control':'private, max-age=60','X-Content-Type-Options':'nosniff'})
    except Exception:
        raise HTTPException(422, 'ساخت پیش‌نمایش این فایل ممکن نیست.') from None
