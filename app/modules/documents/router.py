"""HTTP entry points for the document archive."""
from fastapi import APIRouter, Depends, Response, Query
from app.api.v1.auth import current_user
from . import service

router = APIRouter(prefix='/api/documents', tags=['Document archive'], dependencies=[Depends(current_user)])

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
