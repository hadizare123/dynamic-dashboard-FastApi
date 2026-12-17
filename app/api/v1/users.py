from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.models.auth import User, LoginSession
from app.api.v1.auth import require_admin, csrf_check
from app.api.v1.roles import router as roles_router
from app.api.v1.resources import router as resources_router
from app.api.v1.role_permissions import router as role_permissions_router
from app.services.passwords import hash_password


users_router = APIRouter(prefix="/api/admin/users", tags=["Users"], dependencies=[Depends(require_admin), Depends(csrf_check)])


class UserWrite(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str | None = Field(default=None, min_length=12, max_length=256)
    isActive: bool = True

    @field_validator("username")
    @classmethod
    def clean_username(cls, value):
        value = value.strip().casefold()
        if not value or len(value) > 100:
            raise ValueError("نام کاربری معتبر وارد کنید.")
        return value


def serialize(user):
    return {"userId": user.user_id, "username": user.username, "isActive": user.is_active,
            "isAdmin": user.is_admin, "createdAt": user.created_at}


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است.")


@users_router.get("")
def list_users(db: Session = Depends(get_db)):
    return [serialize(user) for user in db.query(User).order_by(User.user_id).all()]

@users_router.get("/search")
def search_users(q: str = Query(min_length=1, max_length=100), db: Session = Depends(get_db)):
    term = q.strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
    if not term:
        return []
    condition = User.username.icontains(term, autoescape=True)
    if term.isascii() and term.isdigit() and len(term) <= 18:
        condition = or_(condition, User.user_id == int(term))
    return [serialize(user) for user in db.query(User).filter(condition).order_by(User.user_id).limit(30).all()]


@users_router.post("", status_code=201)
def create_user(payload: UserWrite, db: Session = Depends(get_db)):
    if payload.password is None:
        raise HTTPException(422, "برای کاربر جدید رمز عبور وارد کنید.")
    user = User(username=payload.username, password_hash=hash_password(payload.password),
                is_active=payload.isActive, is_admin=False)
    db.add(user)
    commit(db)
    return serialize(user)


@users_router.put("/{user_id}")
def update_user(user_id: int, payload: UserWrite, db: Session = Depends(get_db), actor: User = Depends(require_admin)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "کاربر پیدا نشد.")
    if user_id == actor.user_id and not payload.isActive:
        raise HTTPException(422, "نمی‌توانید حساب فعلی خود را غیرفعال کنید.")
    user.username = payload.username
    user.is_active = payload.isActive
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    commit(db)
    return serialize(user)


# Keep the existing entry point: the application already mounts users.router.
router = APIRouter()
router.include_router(users_router)
router.include_router(roles_router)
router.include_router(resources_router)
router.include_router(role_permissions_router)
