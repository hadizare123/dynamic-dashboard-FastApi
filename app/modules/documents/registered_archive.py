"""Personnel archive backed by registered PDF records."""
import base64
import binascii
import math
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .categories import categories
from .pdf_approval import archive_files
from .pdf_conversion import invalid_path_part
from .settings import archive_engine, archive_root


def _encode(value):
    return base64.urlsafe_b64encode(value.encode('utf-8')).decode('ascii').rstrip('=')


def _decode(value):
    try:
        return base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True).decode('utf-8')
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise HTTPException(404, 'سند ثبت‌شده پیدا نشد.') from None


def tree(response, page, page_size, search, path):
    response.headers['Cache-Control'] = 'no-store'
    try:
        with archive_engine.connect() as conn:
            if not path:
                needle = search.strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
                people = select(archive_files.c.personnel_number).distinct()
                if needle:
                    people = people.where(archive_files.c.personnel_number.contains(needle, autoescape=True))
                total = conn.scalar(select(func.count()).select_from(people.subquery()))
                pages = max(1, math.ceil(total / page_size))
                page = min(page, pages)
                numbers = conn.scalars(people.order_by(archive_files.c.personnel_number).offset((page - 1) * page_size).limit(page_size))
                nodes = [dict(name=number, path=number, kind='folder', children=[], loaded=False) for number in numbers]
                return dict(nodes=nodes, demo=False, total=total, page=page, pages=pages)
            parts = path.split('/')
            if len(parts) != 1 or invalid_path_part(parts[0]):
                raise HTTPException(404, 'پوشه پیدا نشد.')
            rows = conn.execute(
                select(archive_files.c.file_path, archive_files.c.tag_code,
                       archive_files.c.inserted_at, archive_files.c.user_id,
                       categories.c.title, categories.c.icon_key)
                .select_from(archive_files.outerjoin(categories, archive_files.c.tag_code == categories.c.code))
                .where(archive_files.c.personnel_number == parts[0])
                .order_by(archive_files.c.tag_code, archive_files.c.file_path)
            ).all()
    except SQLAlchemyError:
        raise HTTPException(503, 'خواندن اطلاعات پرونده‌ها از پایگاه داده بایگانی ممکن نیست.') from None

    groups = {}
    for file_path, tag, inserted_at, user_id, title, icon in rows:
        if invalid_path_part(tag):
            continue
        target = Path(file_path)
        if target.suffix.lower() != '.pdf':
            continue
        folder = groups.setdefault(tag, {
            'name': title or tag, 'path': f'{path}/{tag}', 'kind': 'folder', 'children': [],
            'category': {'title': title or tag, 'icon_key': icon},
        })
        folder['children'].append({
            'name': target.name, 'path': f'{path}/{tag}/{_encode(file_path)}',
            'kind': 'file', 'extension': 'pdf',
            'personnel_number': parts[0], 'tag_code': tag,
            'inserted_at': inserted_at, 'user_id': user_id,
            'category': {'title': title or tag, 'icon_key': icon},
        })
    return dict(nodes=list(groups.values()), demo=False)


def document(path):
    parts = path.split('/')
    if len(parts) != 3 or any(invalid_path_part(part) for part in parts):
        raise HTTPException(404, 'سند ثبت‌شده پیدا نشد.')
    file_path = _decode(parts[2])
    try:
        with archive_engine.connect() as conn:
            found = conn.scalar(select(archive_files.c.file_path).where(
                archive_files.c.personnel_number == parts[0],
                archive_files.c.tag_code == parts[1],
                archive_files.c.file_path == file_path,
            ))
    except SQLAlchemyError:
        raise HTTPException(503, 'خواندن اطلاعات پرونده از پایگاه داده بایگانی ممکن نیست.') from None
    if found is None:
        raise HTTPException(404, 'سند ثبت‌شده پیدا نشد.')
    from .service import archive_path
    root = archive_root()
    try:
        relative = Path(found).relative_to(root).as_posix()
    except ValueError:
        raise HTTPException(404, 'مسیر سند خارج از بایگانی است.') from None
    target = archive_path(relative, root)
    if not target.is_file() or target.suffix.lower() != '.pdf':
        raise HTTPException(404, 'فایل ثبت‌شده روی هارد پیدا نشد.')
    return target
