from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from app.models.dashboard_meta import Base


class User(Base):
    __tablename__ = "app_users"
    __table_args__ = {"schema": "dashboard_meta"}
    user_id = Column(Integer, primary_key=True)
    username = Column(String(100), unique=True, nullable=False)
    password_hash = Column(String(512), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    is_admin = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Role(Base):
    __tablename__ = "app_roles"
    __table_args__ = (
        UniqueConstraint("code", name="uq_app_roles_code"),
        CheckConstraint("length(trim(title)) > 0", name="ck_app_roles_title"),
        {"schema": "dashboard_meta"},
    )
    role_id = Column(Integer, primary_key=True)
    code = Column(String(64), nullable=False)
    title = Column(String(120), nullable=False)
    description = Column(String(500), nullable=False, server_default="")


class UserRole(Base):
    __tablename__ = "app_user_roles"
    __table_args__ = (Index("ix_app_user_roles_role_id", "role_id"), {"schema": "dashboard_meta"})
    user_id = Column(Integer, ForeignKey("dashboard_meta.app_users.user_id", name="fk_app_user_roles_user", ondelete="CASCADE"), primary_key=True)
    role_id = Column(Integer, ForeignKey("dashboard_meta.app_roles.role_id", name="fk_app_user_roles_role", ondelete="RESTRICT"), primary_key=True)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    __table_args__ = {"schema": "dashboard_meta"}
    token_hash = Column(String(64), primary_key=True)
    user_id = Column(Integer, ForeignKey("dashboard_meta.app_users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class LoginLimit(Base):
    __tablename__ = "login_limits"
    __table_args__ = {"schema": "dashboard_meta"}
    bucket = Column(String(64), primary_key=True)
    attempts = Column(Integer, nullable=False)
    resets_at = Column(DateTime(timezone=True), nullable=False)
