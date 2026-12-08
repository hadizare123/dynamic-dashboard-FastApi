"""Convert individual JPEG uploads into PDFs under the configured archive root."""
import io
import re
import shutil
import stat
from pathlib import Path, PureWindowsPath

from fastapi import HTTPException

MAX_JPEG_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 30_000_000
APPROVED_PREFIX = '__approved__'
_INVALID_NAME = re.compile(r'[<>:"\\|?*\x00-\x1f]')


def invalid_path_part(part: str):
    return (not part or part in ('.', '..') or part.endswith((' ', '.'))
            or '/' in part or bool(_INVALID_NAME.search(part)) or PureWindowsPath(part).is_reserved())


def is_approved_name(name: str):
    return name.casefold().startswith(APPROVED_PREFIX)


def _pdf_parts(relative: str):
    parts = relative.split('/')
    if len(parts) > 40 or any(invalid_path_part(part) for part in parts):
        raise HTTPException(422, 'مسیر نسبی فایل معتبر نیست.')
    filename = Path(parts[-1])
    if is_approved_name(filename.name):
        raise HTTPException(422, 'پیشوند __approved__ برای فایل‌های تأییدشده رزرو شده است؛ نام تصویر را عوض کنید.')
    if filename.suffix.lower() not in ('.jpg', '.jpeg'):
        raise HTTPException(415, 'فقط فایل‌های JPG و JPEG پشتیبانی می‌شوند.')
    parts[-1] = filename.with_suffix('.pdf').name
    return parts


def _regular_path(path: Path, *, directory: bool):
    info = path.lstat()
    is_link = stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    if is_link or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise HTTPException(422, 'در مسیر خروجی، یک فایل یا پوشهٔ ناسازگار وجود دارد.')


def _existing_pdf(target: Path):
    try:
        _regular_path(target, directory=False)
    except FileNotFoundError:
        return False
    return True


_EXIF_ROTATION = {3: 180, 6: 90, 8: 270}
_MIRRORED_EXIF = {2, 4, 5, 7}


def _write_pdf(source, pdf):
    # Embed the original JPEG stream. PDF rotation does not touch its pixels.
    import pymupdf
    from PIL import Image, ImageOps

    with Image.open(source, formats=['JPEG']) as image:
        width, height = image.size
        if width * height > MAX_PIXELS:
            raise HTTPException(413, 'ابعاد تصویر بیش از حد مجاز است.')
        orientation = image.getexif().get(274, 1)
        image.load()
        if orientation in _MIRRORED_EXIF:
            # Mirrored EXIF orientations need a reflection, not just page rotation.
            # PNG preserves the decoded pixels without another JPEG compression.
            with ImageOps.exif_transpose(image) as oriented, oriented.convert('RGB') as rgb, io.BytesIO() as lossless:
                width, height = rgb.size
                rgb.save(lossless, format='PNG')
                stream = lossless.getvalue()
            orientation = 1
        else:
            source.seek(0)
            stream = source.read()

    with pymupdf.open() as document:
        page = document.new_page(width=width * 72 / 150, height=height * 72 / 150)
        page.insert_image(page.rect, stream=stream)
        page.set_rotation(_EXIF_ROTATION.get(orientation, 0))
        document.save(pdf, deflate=True)


def convert_jpeg(source, relative: str, root: Path):
    try:
        from PIL import Image
    except ImportError:
        raise HTTPException(503, 'کتابخانه Pillow روی سرور نصب نشده یا قابل بارگذاری نیست.') from None

    parts = _pdf_parts(relative)
    result_path = '/'.join(parts)
    try:
        _regular_path(root, directory=True)
        folder = root
        for part in parts[:-1]:
            folder = folder / part
            folder.mkdir(exist_ok=True)
            _regular_path(folder, directory=True)
        target = folder / parts[-1]
        if _existing_pdf(target):
            return {'status': 'skipped', 'path': result_path}

        with io.BytesIO() as pdf:
            try:
                _write_pdf(source, pdf)
            except Image.DecompressionBombError:
                raise HTTPException(413, 'ابعاد تصویر بیش از حد مجاز است.') from None
            except ImportError:
                raise HTTPException(503, 'کتابخانه PyMuPDF روی سرور نصب نشده یا قابل بارگذاری نیست.') from None
            except (OSError, ValueError, SyntaxError, RuntimeError):
                raise HTTPException(422, 'این فایل یک تصویر JPEG سالم نیست یا قابل تبدیل نیست.') from None
            pdf.seek(0)
            try:
                output = target.open('xb')
            except FileExistsError:
                _regular_path(target, directory=False)
                return {'status': 'skipped', 'path': result_path}
            try:
                with output:
                    shutil.copyfileobj(pdf, output)
            except OSError:
                target.unlink(missing_ok=True)
                raise
    except OSError:
        raise HTTPException(503, 'ساخت پوشه یا نوشتن PDF در مقصد ممکن نیست؛ دسترسی و فضای دیسک را بررسی کنید.') from None
    return {'status': 'converted', 'path': result_path}
