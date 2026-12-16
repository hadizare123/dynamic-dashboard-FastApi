from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.api.v1.auth import csrf_check, require_admin
from app.models.auth import Role, User
from app.models.resources import Resource, RoleResource, allowed_levels
from app.services.role_permissions import effective_preview

router = APIRouter(prefix='/api/admin', tags=['Role Permissions'],
                   dependencies=[Depends(require_admin), Depends(csrf_check)])


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    resourceId: Annotated[int, Field(strict=True, gt=0, le=2147483647)]
    expectedLevel: Annotated[int, Field(strict=True, ge=0, le=2)] | None
    accessLevel: Annotated[int, Field(strict=True, ge=1, le=2)] | None


class EditPermissions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    changes: list[Change] = Field(min_length=1, max_length=10000)


class SavedGrant(BaseModel):
    model_config = ConfigDict(extra='forbid')
    resourceId: Annotated[int, Field(strict=True, gt=0, le=2147483647)]
    accessLevel: Annotated[int, Field(strict=True, ge=0, le=2)]


class ClearPermissions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected: list[SavedGrant]


def snapshot(db, role_id):
    stmt = select(RoleResource).where(RoleResource.role_id == role_id).order_by(RoleResource.resource_id)
    return [dict(resourceId=g.resource_id, accessLevel=g.access_level) for g in db.scalars(stmt)]


@router.get('/roles/{role_id}/permissions')
def read_permissions(role_id: int, db: Session = Depends(get_db)):
    if db.get(Role, role_id) is None:
        raise HTTPException(404, 'نقش پیدا نشد.')
    return snapshot(db, role_id)


@router.patch('/roles/{role_id}/permissions')
def edit_permissions(role_id: int, payload: EditPermissions, db: Session = Depends(get_db),
                     actor: User = Depends(require_admin)):
    changes = {change.resourceId: change for change in payload.changes}
    if len(changes) != len(payload.changes):
        raise HTTPException(422, 'هر منبع باید فقط یک بار در درخواست تغییر بیاید.')
    # SHARE conflicts with registry sync's SHARE ROW EXCLUSIVE, but not other editors.
    db.execute(text('LOCK TABLE dashboard_meta.app_resources IN SHARE MODE'))
    if db.scalar(select(Role).where(Role.role_id == role_id).with_for_update()) is None:
        raise HTTPException(404, 'نقش پیدا نشد.')
    resources = {r.resource_id: r for r in db.scalars(select(Resource).where(Resource.resource_id.in_(changes)))}
    grants = {g.resource_id: g for g in db.scalars(select(RoleResource).where(
        RoleResource.role_id == role_id, RoleResource.resource_id.in_(changes)))}
    for rid, change in changes.items():
        resource = resources.get(rid)
        if resource is None:
            raise HTTPException(422, f'منبع پیدا نشد: {rid}')
        grant = grants.get(rid)
        if (grant.access_level if grant is not None else None) != change.expectedLevel:
            raise HTTPException(409, 'مجوزها تغییر کرده‌اند؛ پس از بازخوانی دوباره تلاش کنید.')
        if change.accessLevel is not None and (not resource.is_active or change.accessLevel not in allowed_levels(resource.resource_type)):
            raise HTTPException(422, f'سطح انتخاب‌شده برای این منبع معتبر نیست: {resource.resource_title}')

    for rid, change in changes.items():
        grant = grants.get(rid)
        if change.accessLevel is None:
            if grant is not None:
                db.delete(grant)
        elif grant is None:
            db.add(RoleResource(role_id=role_id, resource_id=rid, access_level=change.accessLevel,
                                updated_by=actor.user_id))
        elif grant.access_level != change.accessLevel:
            grant.access_level = change.accessLevel
            grant.updated_by = actor.user_id
    try:
        db.flush()
        result = snapshot(db, role_id)
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, 'ذخیرهٔ مجوزها به دلیل تداخل داده انجام نشد.') from exc


@router.post('/roles/{role_id}/permissions/clear')
def clear_permissions(role_id: int, payload: ClearPermissions, db: Session = Depends(get_db)):
    expected = {grant.resourceId: grant.accessLevel for grant in payload.expected}
    if len(expected) != len(payload.expected):
        raise HTTPException(422, 'شناسهٔ منابع نباید تکراری باشد.')
    # Serialize with PATCH, which locks the same role before writing grants.
    if db.scalar(select(Role).where(Role.role_id == role_id).with_for_update()) is None:
        raise HTTPException(404, 'نقش پیدا نشد.')
    current = {g['resourceId']: g['accessLevel'] for g in snapshot(db, role_id)}
    if current != expected:
        raise HTTPException(409, 'مجوزها تغییر کرده‌اند؛ پس از بازخوانی دوباره تلاش کنید.')
    try:
        db.execute(delete(RoleResource).where(RoleResource.role_id == role_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, 'پاک‌کردن مجوزها به دلیل تداخل داده انجام نشد.') from exc
    return {'removed': len(current)}


@router.get('/users/{user_id}/permission-preview')
def preview_user_permissions(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, 'کاربر پیدا نشد.')
    return dict(userId=user_id, username=user.username, isActive=user.is_active, isAdmin=user.is_admin,
                **effective_preview(db, user_id))
