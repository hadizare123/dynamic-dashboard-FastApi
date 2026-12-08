from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, func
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
