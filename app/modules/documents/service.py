"""Read-only personnel and generated PDF archives."""
import io
import logging
import os
import stat
from contextlib import closing
from itertools import islice
from pathlib import Path
from fastapi import HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .categories import categories
from .pdf_approval import unregistered_pdf_paths
from .pdf_conversion import is_approved_name
from .settings import archive_engine, archive_root, get_settings

EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png'}
PDF_EXTENSIONS = {'.pdf'}
logger = logging.getLogger(__name__)


def _root(pdf, configured=None):
    if not pdf:
        return archive_root()
    path = (get_settings() if configured is None else configured)['pdf_root_path']
    if not path:
        raise HTTPException(409, 'ابتدا مسیر ذخیره PDF را در تنظیمات بایگانی آماده کنید.')
    return Path(path)


def _is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def archive_path(relative, root=None):
    root = archive_root() if root is None else root
    try:
        parts = relative.split('/')
        if any(part in ('', '.', '..') or (os.name == 'nt' and ('\\' in part or ':' in part or part.endswith((' ', '.')))) for part in parts):
            raise ValueError()
        current = root
        for part in parts:
            current = current / part
            if _is_link(current):
                raise ValueError()
        resolved = current.resolve(strict=True)
        if not resolved.is_relative_to(root):
            raise ValueError()
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(404, 'مسیر سند پیدا نشد.') from None
    return resolved


def _annotate_categories(nodes):
    """Attach display metadata without exposing the admin category list."""
    icon_column = categories.c.get('icon_key')
    if icon_column is None:
        return
    try:
        with archive_engine.connect() as conn:
            rows = conn.execute(select(categories.c.code, categories.c.title, icon_column)).all()
    except SQLAlchemyError:
        # In particular, allow browsing before the optional icon column has been installed.
        logger.warning('Could not read archive category display metadata.', exc_info=True)
        return

    by_code, by_title = {}, {}
    for code, title, icon_key in rows:
        display = {'title': title, 'icon_key': icon_key}
        by_code[os.path.normcase(code)] = display
        title_key = os.path.normcase(title)
        by_title[title_key] = None if title_key in by_title else display

    def attach(items):
        for node in items:
            # <personnel>/<category>/<file>; files deeper in the category inherit it.
            parts = node['path'].split('/', 2)
            is_folder = node['kind'] == 'folder'
            if len(parts) == (2 if is_folder else 3):
                key = os.path.normcase(parts[1])
                category = by_code.get(key) or by_title.get(key)
                if category:
                    node['category'] = category
            if is_folder:
                attach(node['children'])

    attach(nodes)


def tree(response: Response, page=1, page_size=50, search='', path='', *, pdf=False):
    response.headers['Cache-Control'] = 'no-store'
    configured = get_settings() if pdf else None
    root = _root(pdf, configured)
    main = Path(configured['root_path']) if configured and configured.get('root_path') else None
    overlapping = main is not None and (root.is_relative_to(main) or main.is_relative_to(root))
    extensions = PDF_EXTENSIONS if pdf else EXTENSIONS
    demo = not pdf and root.name == 'archive_demo'
    count = 0

    def describe(item):
        if _is_link(item) or (not pdf and item.name.startswith('.')):
            return None
        node = {'name': item.name, 'path': item.relative_to(root).as_posix()}
        if item.is_dir():
            return dict(node, kind='folder', children=[])
        if pdf and is_approved_name(item.name):
            return None
        if item.suffix.lower() in extensions and item.is_file():
            return dict(node, kind='file', extension=item.suffix.lower()[1:], size=item.stat().st_size)
        return None

    def scan(folder, depth=0):
        nonlocal count
        if depth > (39 if pdf else 12):
            return []
        nodes = []
        for item in folder.iterdir():
            try:
                node = describe(item)
            except FileNotFoundError:
                # File may have just been renamed by approval.
                continue
            if not node:
                continue
            count += 1
            if count > 20000:
                raise HTTPException(413, 'تعداد فایل‌های این پوشه برای نمایش یک‌جا بیش از حد مجاز است.')
            if node['kind'] == 'folder':
                node['children'] = scan(item, depth + 1)
            nodes.append(node)
        return sorted(nodes, key=lambda node: (node['kind'] != 'folder', node['name']))

    def file_paths(nodes):
        for node in nodes:
            if node['kind'] == 'file':
                yield node['path']
            else:
                yield from file_paths(node['children'])

    def filter_pending(nodes, pending=None):
        result = []
        for node in nodes:
            if node['kind'] == 'file':
                if pending is None or node['path'] in pending:
                    result.append(node)
            else:
                node['children'] = filter_pending(node['children'], pending)
                if node['children']:
                    result.append(node)
        return result

    def pending_candidates(folder, depth=0):
        if depth > 39:
            return
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    item = Path(entry.path)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not _is_link(item):
                                yield from pending_candidates(item, depth + 1)
                        elif (not is_approved_name(entry.name)
                              and item.suffix.lower() in PDF_EXTENSIONS
                              and entry.is_file(follow_symlinks=False) and not _is_link(item)):
                            yield item.relative_to(root).as_posix()
                    except FileNotFoundError:
                        continue
        except FileNotFoundError:
            return

    def has_pending(folder):
        # Stop at the first matching document; do not build child nodes for collapsed folders.
        with closing(pending_candidates(folder)) as candidates:
            if not overlapping:
                return next(candidates, None) is not None
            while batch := list(islice(candidates, 100)):
                if unregistered_pdf_paths(root, batch):
                    return True
            return False

    def normalized(value):
        return value.casefold().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك', '01234567890123456789یک'))

    try:
        if not root.is_dir() or _is_link(root):
            if pdf:
                raise HTTPException(503, 'پوشهٔ ذخیره PDF روی سرور قابل خواندن نیست.')
            return {'nodes': [], 'demo': demo, 'total': 0, 'page': 1, 'pages': 1}
        if path:
            folder = archive_path(path, root)
            if not folder.is_dir():
                raise HTTPException(404, 'پوشه پیدا نشد.')
            nodes = scan(folder)
            if pdf:
                pending = unregistered_pdf_paths(root, file_paths(nodes)) if overlapping else None
                nodes = filter_pending(nodes, pending)
            elif nodes:
                _annotate_categories(nodes)
            return {'nodes': nodes, 'demo': demo}
        # Root-level search is paginated after excluding folders with no pending PDFs.
        needle = normalized(search.strip())
        candidates = []
        with os.scandir(root) as entries:
            for entry in entries:
                if (not pdf and entry.name.startswith('.')) or (needle and needle not in normalized(entry.name)):
                    continue
                directory = entry.is_dir(follow_symlinks=False)
                if not directory and (not pdf or is_approved_name(entry.name)
                                      or Path(entry.name).suffix.lower() not in extensions):
                    continue
                item = Path(entry.path)
                try:
                    if _is_link(item) or (not directory and not entry.is_file(follow_symlinks=False)):
                        continue
                except FileNotFoundError:
                    continue
                if pdf and directory and not has_pending(item):
                    continue
                candidates.append((not directory, entry.name))
        if overlapping:
            pending = unregistered_pdf_paths(root, (name for is_file, name in candidates if is_file))
            candidates = [(is_file, name) for is_file, name in candidates if not is_file or name in pending]
        candidates.sort()
        total = len(candidates)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        nodes = []
        for is_file, name in candidates[(page - 1) * page_size:page * page_size]:
            if is_file:
                try:
                    node = describe(root / name)
                except FileNotFoundError:
                    continue
                if node and node['kind'] == 'file':
                    nodes.append(node)
            else:
                nodes.append({'name': name, 'path': name, 'kind': 'folder', 'children': [], 'loaded': False})
        return {'nodes': nodes, 'demo': demo, 'total': total, 'page': page, 'pages': pages}
    except OSError:
        raise HTTPException(503, 'خواندن پوشه بایگانی ممکن نیست.') from None



def document(relative, *, pdf=False):
    root = _root(pdf)
    path = archive_path(relative, root)
    extensions = PDF_EXTENSIONS if pdf else EXTENSIONS
    if not path.is_file() or path.suffix.lower() not in extensions:
        raise HTTPException(404, 'سند پشتیبانی‌شده پیدا نشد.')
    return path


def file(path: str, *, pdf=False, registered=False):
    if registered:
        from .registered_archive import document as registered_document
        target = registered_document(path)
    else:
        target = document(path, pdf=pdf)
    return FileResponse(target, filename=target.name, content_disposition_type='inline',
                        headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


def thumbnail(path: str, *, pdf=False, registered=False):
    if registered:
        from .registered_archive import document as registered_document
        target = registered_document(path)
    else:
        target = document(path, pdf=pdf)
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
