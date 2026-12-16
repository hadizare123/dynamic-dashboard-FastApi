from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.api.v1.auth import csrf_check, require_admin
from app.models.resources import Resource, allowed_levels
from app.services.resource_catalog import CATALOG
from app.services.resource_registry import RegistryConflict, synchronize_resources

router = APIRouter(prefix='/api/admin/resources', tags=['Resources'],
                   dependencies=[Depends(require_admin), Depends(csrf_check)])


def levels(kind):
    return [int(level) for level in allowed_levels(kind)]


@router.get('')
def list_resources(include_inactive: bool = False, db: Session = Depends(get_db)):
    stmt = select(Resource)
    if not include_inactive:
        stmt = stmt.where(Resource.is_active.is_(True))
    rows = db.scalars(stmt.order_by(Resource.parent_id.nulls_first(), Resource.sort_order, Resource.resource_id))
    return [dict(resourceId=row.resource_id, parentId=row.parent_id, code=row.resource_code,
                 title=row.resource_title, type=row.resource_type, routeName=row.route_name,
                 sortOrder=row.sort_order, isActive=row.is_active, managedByRegistry=row.managed_by_registry,
                 allowedLevels=levels(row.resource_type)) for row in rows]


@router.get('/catalog')
def get_catalog():
    return [dict(code=item.code, parentCode=item.parent, title=item.title, type=item.kind.value,
                 routeName=item.route, sortOrder=item.order, allowedLevels=levels(item.kind)) for item in CATALOG]


@router.post('/sync')
def sync_catalog(db: Session = Depends(get_db)):
    try:
        counts = synchronize_resources(db)
        db.commit()
        return counts
    except RegistryConflict as exc:
        db.rollback()
        raise HTTPException(409, f'کد منبع با شناسنامه سازگار نیست: {exc.args[0]}') from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, 'همگام‌سازی به دلیل تداخل با منابع موجود انجام نشد.') from exc
