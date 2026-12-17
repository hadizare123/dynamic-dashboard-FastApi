import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.models.auth import User, LoginSession, LoginLimit, UserRole
from app.models.resources import AccessLevel, Resource, ResourceType, RoleResource
from app.services.passwords import hash_password, verify_password
from app.services.archive_category_access import archive_permissions

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
COOKIE = "dashboard_session"
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))
ALLOWED_ORIGINS = set(os.getenv("DASHBOARD_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(","))


def csrf_check(request: Request):
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if request.headers.get("X-Dashboard-CSRF") != "1" or (origin and origin not in ALLOWED_ORIGINS):
        raise HTTPException(403, "درخواست معتبر نیست.")


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_user(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE, "")
    session = db.get(LoginSession, token_digest(token)) if token else None
    if session is None or session.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(401, "برای ادامه وارد حساب خود شوید.")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "برای ادامه وارد حساب خود شوید.")
    return user


def require_admin(user: User = Depends(current_user)):
    if not user.is_admin:
        raise HTTPException(403, "دسترسی مدیر مورد نیاز است.")
    return user


def public_user(user):
    return {"userId": user.user_id, "username": user.username, "isAdmin": user.is_admin}


SYSTEM_CODES = ("dashboard", "archive")



def allowed_systems(db: Session, user: User) -> list[str]:

    stmt = (
        select(Resource.resource_code)
        .join(
            RoleResource,
            RoleResource.resource_id == Resource.resource_id
        )
        .join(
            UserRole,
            UserRole.role_id == RoleResource.role_id
        )
        .where(
            UserRole.user_id == user.user_id,
            RoleResource.access_level == AccessLevel.OPEN,
            Resource.resource_type == ResourceType.SYSTEM.value,
            Resource.is_active.is_(True),
            Resource.parent_id.is_(None),
            Resource.resource_code.in_(SYSTEM_CODES),
            )
        .distinct()
    )

    return list(
        db.scalars(
            stmt.order_by(Resource.resource_code)
        )
    )

def require_system(code: str):
    if code not in SYSTEM_CODES:
        raise ValueError(f"Unknown system: {code}")

    def check(user: User = Depends(current_user), db: Session = Depends(get_db)):
        if code not in allowed_systems(db, user):
            raise HTTPException(403, "نقش‌های شما مجوز ورود به این سامانه را ندارند.")

    return check


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


def limit_login(db, request, username):
    now = datetime.now(timezone.utc)
    for label, threshold in (("ip:" + (request.client.host if request.client else "unknown"), 30),
                             ("user:" + username, 10)):
        bucket = token_digest(label)
        db.execute(insert(LoginLimit).values(bucket=bucket, attempts=0, resets_at=now + timedelta(minutes=5)).on_conflict_do_nothing())
        counter = db.query(LoginLimit).filter_by(bucket=bucket).with_for_update().one()
        if counter.resets_at <= now:
            counter.attempts = 0
            counter.resets_at = now + timedelta(minutes=5)
        if counter.attempts >= threshold:
            db.commit()
            raise HTTPException(429, "تلاش‌های ورود زیاد است؛ چند دقیقه بعد دوباره امتحان کنید.", headers={"Retry-After": "300"})
        counter.attempts += 1
    db.commit()


@router.post("/login", dependencies=[Depends(csrf_check)])
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    username = payload.username.strip().casefold()
    limit_login(db, request, username)
    user = db.query(User).filter_by(username=username).first()
    valid = verify_password(payload.password, user.password_hash if user else DUMMY_HASH)
    if not valid or user is None or not user.is_active:
        raise HTTPException(401, "نام کاربری یا رمز عبور نادرست است.")
    now = datetime.now(timezone.utc)
    db.query(LoginSession).filter(LoginSession.expires_at <= now).delete(synchronize_session=False)
    old = request.cookies.get(COOKIE)
    if old:
        db.query(LoginSession).filter_by(token_hash=token_digest(old)).delete()
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token_hash=token_digest(token), user_id=user.user_id, expires_at=now + timedelta(hours=8)))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=8 * 3600, httponly=True, samesite="lax",
                        secure=os.getenv("DASHBOARD_COOKIE_SECURE", "").lower() == "true" or request.url.scheme == "https", path="/")
    response.headers["Cache-Control"] = "no-store"
    return public_user(user)


@router.get("/me")
def me(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    systems = allowed_systems(db, user)
    return {**public_user(user), "allowedSystems": systems,
            **(archive_permissions(db, user) if "archive" in systems else {"archiveAccess": {}, "archiveCategoryAccess": {}})}


@router.post("/logout", dependencies=[Depends(csrf_check)])
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE)
    if token:
        db.query(LoginSession).filter_by(token_hash=token_digest(token)).delete()
        db.commit()
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}
