"""Register PDFs in the configured personnel archive, including legacy queue files."""
import errno
import os
import re
import shutil
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import BigInteger, Column, DateTime, MetaData, String, Table, Text, func, insert, select
from sqlalchemy.exc import IntegrityError, ProgrammingError, SQLAlchemyError

from .categories import categories
from .pdf_conversion import APPROVED_PREFIX, _regular_path, invalid_path_part, is_approved_name
from .settings import archive_engine

LEGACY_STAGING = '__pdf_pending__'
_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
archive_files = Table(
    'archive_pdf_files', MetaData(),
    Column('personnel_number', String(32), nullable=False),
    Column('file_path', Text, primary_key=True),
    Column('tag_code', String(50), nullable=False),
    Column('inserted_at', DateTime(timezone=True), server_default=func.now()),
    Column('user_id', BigInteger),
)


def unregistered_pdf_paths(root: Path, relative_paths):
    paths = {relative: str(root / relative) for relative in relative_paths}
    if not paths:
        return set()
    registered_targets = set()
    try:
        with archive_engine.connect() as conn:
            values = list(paths.values())
            for offset in range(0, len(values), 500):
                registered_targets.update(conn.scalars(select(archive_files.c.file_path).where(
                    archive_files.c.file_path.in_(values[offset:offset + 500])
                )))
    except SQLAlchemyError:
        raise HTTPException(503, 'خواندن فهرست PDFهای مقصد ممکن نیست.') from None
    return {relative for relative, path in paths.items() if path not in registered_targets}


def conversion_path(relative: str, personnel: str | None):
    if any(part.casefold() == LEGACY_STAGING for part in relative.split('/')[:-1]):
        raise HTTPException(422, 'نام __pdf_pending__ برای پوشه‌های قدیمی صف رزرو شده است.')
    if personnel is None:
        return relative
    number = personnel.translate(_DIGITS)
    if not re.fullmatch(r'[0-9]{1,32}', number):
        raise HTTPException(422, 'شمارهٔ پرسنلی باید ۱ تا ۳۲ رقم باشد.')
    return f'{number}/{relative}'


def _source_file(root: Path, relative: str):
    parts = relative.split('/')
    person_index = 1 if parts[0] == LEGACY_STAGING else 0
    if (not person_index + 2 <= len(parts) <= 40
            or not parts[-1].lower().endswith('.pdf') or any(invalid_path_part(part) for part in parts)):
        raise HTTPException(422, 'مسیر فایل PDF معتبر نیست.')
    if is_approved_name(parts[-1]):
        raise HTTPException(409, 'این PDF قبلاً از صف تأیید خارج شده است.')
    number = parts[person_index].translate(_DIGITS)
    if not re.fullmatch(r'[0-9]{1,32}', number):
        raise HTTPException(422, 'PDF باید داخل زیرپوشهٔ شمارهٔ پرسنلی باشد.')
    path = root
    try:
        _regular_path(path, directory=True)
        for i, part in enumerate(parts):
            path /= part
            _regular_path(path, directory=(i < len(parts) - 1))
    except (OSError, HTTPException):
        raise HTTPException(404, 'PDF در مسیر ذخیره PDF پیدا نشد؛ بایگانی را بازخوانی کنید.') from None
    return number, path


def _publish(source: Path, target: Path):
    with source.open('rb') as pdf:
        if pdf.read(5) != b'%PDF-':
            raise HTTPException(422, 'فایل انتخاب‌شده یک PDF معتبر نیست.')
        pdf.seek(0)
        output = target.open('xb')
        try:
            with output:
                shutil.copyfileobj(pdf, output)
                output.flush()
                os.fsync(output.fileno())
        except OSError:
            target.unlink(missing_ok=True)
            raise


def _same_pdf(source: Path, target: Path):
    try:
        _regular_path(target, directory=False)
    except FileNotFoundError:
        return False
    with source.open('rb') as left, target.open('rb') as right:
        while chunk := left.read(1024 * 1024):
            if chunk != right.read(len(chunk)):
                return False
        return not right.read(1)


def _rename_without_overwrite(source: Path, marked: Path):
    if os.name == 'nt':
        source.rename(marked)  # Windows rename fails if the destination already exists.
    else:
        os.link(source, marked, follow_symlinks=False)
        try:
            source.unlink()
        except OSError:
            marked.unlink(missing_ok=True)
            raise


def _mark_source(source: Path):
    try:
        _rename_without_overwrite(source, source.with_name(f'{APPROVED_PREFIX}{source.name}'))
    except OSError as exc:
        if not isinstance(exc, FileExistsError) and exc.errno != errno.ENAMETOOLONG and getattr(exc, 'winerror', None) != 206:
            raise
        _rename_without_overwrite(source, source.with_name(f'{APPROVED_PREFIX}{uuid4().hex}{source.suffix}'))


def _identity(path: Path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def approve_pdf(relative: str, category_id: int, pdf_root: Path, main_root: Path, *, user_id: int):
    number, source = _source_file(pdf_root, relative)
    conflict = 'یک PDF هم‌نام در مقصد وجود دارد؛ هیچ فایلی بازنویسی نشد.'
    published = False
    try:
        if not main_root.is_absolute() or main_root == Path(main_root.anchor):
            raise HTTPException(409, 'مسیر پوشه اصلی بایگانی در تنظیمات معتبر نیست.')
        _regular_path(main_root, directory=True)
        before = _identity(source)
        with archive_engine.begin() as conn:
            tag = conn.scalar(select(categories.c.code).where(categories.c.category_id == category_id))
            if tag is None:
                raise HTTPException(404, 'دسته‌بندی انتخاب‌شده دیگر وجود ندارد.')
            if invalid_path_part(tag):
                raise HTTPException(422, 'کد دسته‌بندی برای نام پوشه معتبر نیست؛ کد آن را در تعریف دسته‌بندی اصلاح کنید.')
            target = main_root / number / tag / source.name
            if len(str(target).encode('utf-8')) > 2000:
                raise HTTPException(422, 'مسیر نهایی بیش از حد طولانی است.')
            record = {'personnel_number': number, 'file_path': str(target), 'tag_code': tag}
            if source == target:
                raise HTTPException(409, 'مسیر PDF مبدأ و مقصد یکسان است؛ مسیرهای بایگانی را بررسی کنید.')
            previous = conn.execute(select(archive_files).where(
                archive_files.c.file_path == str(target)
            )).mappings().one_or_none()
            # Check destination directories before inspecting or opening its file.
            folder = main_root
            for part in (number, tag):
                folder /= part
                folder.mkdir(exist_ok=True)
                _regular_path(folder, directory=True)
            if previous is not None:
                if (previous['personnel_number'] != number or previous['tag_code'] != tag
                        or not _same_pdf(source, target)):
                    raise HTTPException(409, conflict)
            else:
                conn.execute(insert(archive_files).values(**record, user_id=user_id))
                _publish(source, target)
                published = True
        # Mark the source only after the database transaction has committed.
        try:
            if _identity(source) != before:
                return dict(record, queue_removed=False)
            _mark_source(source)
        except OSError:
            return dict(record, queue_removed=False)
        return dict(record, queue_removed=True)
    except (FileExistsError, IntegrityError):
        raise HTTPException(409, conflict) from None
    except ProgrammingError as exc:
        state = getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', None)
        if state == '42P01':
            raise HTTPException(503, 'جدول ثبت PDF یا دسته‌بندی موجود نیست؛ فایل‌های SQL نصب را بررسی کنید.') from None
        raise
    except SQLAlchemyError:
        detail = ('فایل در مقصد نوشته شد ولی ثبت در دیتابیس قابل تأیید نیست؛ قبل از تکرار، رکورد و فایل مقصد را بررسی کنید.'
                  if published else 'ارتباط با پایگاه داده برای ثبت PDF برقرار نشد.')
        raise HTTPException(503, detail) from None
    except OSError:
        raise HTTPException(503, 'نوشتن PDF در پوشه اصلی بایگانی ممکن نیست؛ دسترسی و فضای دیسک را بررسی کنید.') from None
