"""HTTP entry points for the document archive."""
from pathlib import Path
from tempfile import SpooledTemporaryFile

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from app.api.v1.auth import current_user, csrf_check, require_system
from app.Directory.database import get_db
from app.services.archive_category_access import archive_permissions
from pydantic import BaseModel, Field
from . import categories, pdf_approval, pdf_conversion, registered_archive, service, settings

router = APIRouter(prefix='/api/documents', tags=['Document archive'], dependencies=[Depends(require_system('archive'))])
router.include_router(categories.make_router(csrf_check))


def archive_access(actor=Depends(current_user), db=Depends(get_db)):
    return archive_permissions(db, actor)['archiveAccess']


def require_archive(key):
    def check(actor=Depends(current_user), access=Depends(archive_access)):
        if not access.get(key):
            raise HTTPException(403, 'مجوز این عملیات را ندارید.')
        return actor
    return check


@router.get('/pdf/categories', dependencies=[Depends(require_archive('category'))])
def get_pdf_category_options(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return categories.pdf_category_options()

class ArchiveSettings(BaseModel):
    root_path: str | None = Field(default=None, min_length=1, max_length=4096)
    pdf_root_path: str | None = Field(default=None, min_length=1, max_length=4096)

@router.get('/settings')
def get_settings(access=Depends(archive_access)):
    if access['settings']:
        return settings.get_settings()
    if not (access['pdf_pending'] or access['convert_pdf']):
        raise HTTPException(403, 'مجوز مشاهده تنظیمات را ندارید.')
    config = settings.get_settings()
    return {key: 'تنظیم شده' if config[key] else '' for key in ('root_path', 'pdf_root_path')}

@router.put('/settings', dependencies=[Depends(require_archive('save')), Depends(csrf_check)])
def update_settings(payload: ArchiveSettings):
    return settings.save_settings(root_path=payload.root_path, pdf_root_path=payload.pdf_root_path)

@router.post('/convert-pdf', dependencies=[Depends(require_archive('convert')), Depends(csrf_check)])
async def convert_pdf(request: Request, path: str = Query(min_length=1, max_length=1024),
                      personnel: str | None = Query(None, min_length=1, max_length=32)):
    output_path = pdf_approval.conversion_path(path, personnel)
    configured = await run_in_threadpool(settings.get_settings)
    root = configured['pdf_root_path']
    if not root:
        raise HTTPException(409, 'ابتدا مسیر ذخیره PDF را در تنظیمات بایگانی آماده کنید.')

    size = 0
    with SpooledTemporaryFile(max_size=1024 * 1024) as source:
        async for chunk in request.stream():
            size += len(chunk)
            if size > pdf_conversion.MAX_JPEG_BYTES:
                raise HTTPException(413, 'حجم هر تصویر نباید بیشتر از ۲۵ مگابایت باشد.')
            await run_in_threadpool(source.write, chunk)
        if not size:
            raise HTTPException(422, 'فایل تصویر خالی است.')
        await run_in_threadpool(source.seek, 0)
        return await run_in_threadpool(pdf_conversion.convert_jpeg, source, output_path, Path(root))


class PdfApproval(BaseModel):
    path: str = Field(min_length=1, max_length=1200)
    category_id: int = Field(gt=0)


@router.post('/pdf/approve', dependencies=[Depends(csrf_check)])
def approve_pdf(payload: PdfApproval, actor=Depends(require_archive('approve'))):
    cfg = settings.get_settings()
    if not cfg['pdf_root_path'] or not cfg['root_path']:
        raise HTTPException(409, 'ابتدا هر دو مسیر را در تنظیمات بایگانی بررسی کنید.')
    return pdf_approval.approve_pdf(payload.path, payload.category_id, Path(cfg['pdf_root_path']),
                                    Path(cfg['root_path']), user_id=actor.user_id)

@router.get('/tree', dependencies=[Depends(require_archive('documents'))])
def get_tree(response: Response, page: int = Query(1, ge=1),
             page_size: int = Query(50, ge=1, le=100),
             search: str = Query('', max_length=200), path: str = ''):
    return registered_archive.tree(response, page=page, page_size=page_size, search=search, path=path)

@router.get('/file', dependencies=[Depends(require_archive('documents'))])
def get_file(path: str):
    return service.file(path, registered=True)

@router.get('/thumbnail', dependencies=[Depends(require_archive('documents'))])
def get_thumbnail(path: str):
    return service.thumbnail(path, registered=True)


@router.get('/pdf/tree', dependencies=[Depends(require_archive('pdf_pending'))])
def get_pdf_tree(response: Response, page: int = Query(1, ge=1),
                 page_size: int = Query(50, ge=1, le=100),
                 search: str = Query('', max_length=200), path: str = Query('', max_length=4096)):
    return service.tree(response, page=page, page_size=page_size, search=search, path=path, pdf=True)


@router.get('/pdf/file', dependencies=[Depends(require_archive('pdf_pending'))])
def get_pdf_file(path: str = Query(min_length=1, max_length=4096)):
    return service.file(path, pdf=True)


@router.get('/pdf/thumbnail', dependencies=[Depends(require_archive('pdf_pending'))])
def get_pdf_thumbnail(path: str = Query(min_length=1, max_length=4096)):
    return service.thumbnail(path, pdf=True)
