"""HTTP entry points for the document archive."""
from fastapi import APIRouter, Depends, Response, Query
from app.api.v1.auth import current_user, require_admin, csrf_check
from pydantic import BaseModel, Field
from . import settings
from . import service

router = APIRouter(prefix='/api/documents', tags=['Document archive'], dependencies=[Depends(current_user)])

class ArchiveSettings(BaseModel):
    root_path: str | None = Field(default=None, min_length=1, max_length=4096)
    pdf_root_path: str | None = Field(default=None, min_length=1, max_length=4096)

@router.get('/settings', dependencies=[Depends(require_admin)])
def get_settings():
    return settings.get_settings()

@router.put('/settings', dependencies=[Depends(require_admin), Depends(csrf_check)])
def update_settings(payload: ArchiveSettings):
    return settings.save_settings(root_path=payload.root_path, pdf_root_path=payload.pdf_root_path)

@router.get('/tree')
def get_tree(response: Response, page: int = Query(1, ge=1),
             page_size: int = Query(50, ge=1, le=100),
             search: str = Query('', max_length=200), path: str = ''):
    return service.tree(response, page=page, page_size=page_size, search=search, path=path)

@router.get('/file')
def get_file(path: str):
    return service.file(path)

@router.get('/thumbnail')
def get_thumbnail(path: str):
    return service.thumbnail(path)
