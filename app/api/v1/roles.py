from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.api.v1.auth import csrf_check, require_admin
from app.models.auth import Role, User, UserRole


router = APIRouter(prefix="/api/admin", tags=["Roles"],
                   dependencies=[Depends(require_admin), Depends(csrf_check)])
Id = Annotated[int, Path(gt=0, le=2147483647)]


class RoleWrite(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)

    @field_validator("code", "title", "description", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class UserRoleUpdate(BaseModel):
    roleId: int = Field(gt=0, le=2147483647)


class UserRoleWrite(UserRoleUpdate):
    userId: int = Field(gt=0, le=2147483647)


def serialize_role(role):
    return {"roleId": role.role_id, "code": role.code, "title": role.title, "description": role.description}


def serialize_assignment(user, role):
    return {"userId": user.user_id, "username": user.username, "isActive": user.is_active,
            "roleId": role.role_id, "roleCode": role.code, "roleTitle": role.title}


def commit(db, conflict_message):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, conflict_message) from exc


def find_role(db, role_id):
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "نقش پیدا نشد.")
    return role


@router.get("/roles")
def list_roles(db: Session = Depends(get_db)):
    return [serialize_role(role) for role in db.query(Role).order_by(Role.title, Role.role_id)]


@router.post("/roles", status_code=201)
def create_role(payload: RoleWrite, db: Session = Depends(get_db)):
    role = Role(**payload.model_dump())
    db.add(role)
    commit(db, "این کد نقش قبلاً ثبت شده است.")
    return serialize_role(role)


@router.put("/roles/{role_id}")
def update_role(role_id: Id, payload: RoleWrite, db: Session = Depends(get_db)):
    role = find_role(db, role_id)
    role.code, role.title, role.description = payload.code, payload.title, payload.description
    commit(db, "این کد نقش قبلاً ثبت شده است.")
    return serialize_role(role)


@router.delete("/roles/{role_id}", status_code=204)
def delete_role(role_id: Id, db: Session = Depends(get_db)):
    role = find_role(db, role_id)
    db.delete(role)
    commit(db, "این نقش به کاربر یا منبع متصل است. ابتدا تخصیص‌های آن را بردارید.")
    return Response(status_code=204)


@router.get("/user-roles")
def list_user_roles(db: Session = Depends(get_db),
                    user_id: Annotated[int | None, Query(alias="userId", gt=0, le=2147483647)] = None):
    rows = (db.query(User, Role).select_from(UserRole)
            .join(User, User.user_id == UserRole.user_id)
            .join(Role, Role.role_id == UserRole.role_id))
    if user_id is not None:
        rows = rows.filter(UserRole.user_id == user_id)
    return [serialize_assignment(user, role)
            for user, role in rows.order_by(User.username, Role.title, Role.role_id)]


@router.post("/user-roles", status_code=201)
def assign_role(payload: UserRoleWrite, db: Session = Depends(get_db)):
    user = db.get(User, payload.userId)
    if user is None:
        raise HTTPException(404, "کاربر پیدا نشد.")
    role = find_role(db, payload.roleId)
    if db.get(UserRole, (user.user_id, role.role_id)) is not None:
        raise HTTPException(409, "این نقش قبلاً به این کاربر تخصیص داده شده است.")
    result = serialize_assignment(user, role)
    db.add(UserRole(user_id=user.user_id, role_id=role.role_id))
    commit(db, "تخصیص ثبت نشد. ممکن است قبلاً ثبت شده باشد یا کاربر یا نقش دیگر موجود نباشد.")
    return result


@router.put("/user-roles/{user_id}/{role_id}")
def update_user_role(user_id: Id, role_id: Id, payload: UserRoleUpdate, db: Session = Depends(get_db)):
    assignment = db.get(UserRole, (user_id, role_id), with_for_update=True)
    if assignment is None:
        raise HTTPException(404, "این تخصیص پیدا نشد.")
    role = find_role(db, payload.roleId)
    user = db.get(User, user_id)
    result = serialize_assignment(user, role)
    assignment.role_id = role.role_id
    commit(db, "تغییر نقش ذخیره نشد. ممکن است نقش جدید قبلاً به این کاربر تخصیص داده شده یا دیگر موجود نباشد.")
    return result


@router.delete("/user-roles/{user_id}/{role_id}", status_code=204)
def unassign_role(user_id: Id, role_id: Id, db: Session = Depends(get_db)):
    assignment = db.get(UserRole, (user_id, role_id))
    if assignment is None:
        raise HTTPException(404, "این تخصیص پیدا نشد.")
    db.delete(assignment)
    db.commit()
    return Response(status_code=204)
