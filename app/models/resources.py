"""Resource catalog and per-role grants. Install migration 002 for database triggers."""
from enum import Enum, IntEnum

from sqlalchemy import (Boolean, CheckConstraint, Column, DateTime, ForeignKey,
                        Identity, Index, Integer, SmallInteger, String, func)
from app.models.auth import Base, Role, User


class ResourceType(str, Enum):
    SYSTEM = 'SYSTEM'
    MENU = 'MENU'
    FORM = 'FORM'
    SECTION = 'SECTION'
    FIELD = 'FIELD'
    ACTION = 'ACTION'
    GRID = 'GRID'
    COLUMN = 'COLUMN'
    TAB = 'TAB'
    REPORT = 'REPORT'


class AccessLevel(IntEnum):
    HIDDEN = 0
    READ_ONLY = 1  # Disabled for ACTION
    OPEN = 2       # Visible for containers; enabled for ACTION


def allowed_levels(kind: ResourceType):
    kind = ResourceType(kind)
    if kind in (ResourceType.FIELD, ResourceType.COLUMN, ResourceType.ACTION):
        return tuple(AccessLevel)
    return AccessLevel.HIDDEN, AccessLevel.OPEN


class Timestamps:
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(),
                        server_onupdate=func.statement_timestamp())


class Resource(Timestamps, Base):
    __tablename__ = 'app_resources'
    __table_args__ = (
        CheckConstraint('parent_id <> resource_id'),
        CheckConstraint("btrim(resource_title) <> ''"),
        CheckConstraint("resource_code ~ '^[a-zA-Z][a-zA-Z0-9_-]*([.][a-zA-Z0-9_-]+)*$'"),
        CheckConstraint('resource_type IN (' + ','.join(repr(t.value) for t in ResourceType) + ')'),
        Index('ix_resources_tree', 'parent_id', 'sort_order', 'resource_id'),
        {'schema': 'dashboard_meta'},
    )
    resource_id = Column(Integer, Identity(), primary_key=True)
    parent_id = Column(Integer, ForeignKey('dashboard_meta.app_resources.resource_id', ondelete='RESTRICT'))
    resource_code = Column(String(200), nullable=False, unique=True)
    resource_title = Column(String(160), nullable=False)
    resource_type = Column(String(16), nullable=False)
    route_name = Column(String(160))
    sort_order = Column(Integer, nullable=False, server_default='0')
    is_active = Column(Boolean, nullable=False, server_default='true')
    managed_by_registry = Column(Boolean, nullable=False, server_default='false')


class RoleResource(Timestamps, Base):
    __tablename__ = 'app_role_resources'
    __table_args__ = (
        CheckConstraint('access_level IN (0,1,2)'),
        Index('ix_role_resources_resource', 'resource_id'),
        Index('ix_role_resources_actor', 'updated_by'),
        {'schema': 'dashboard_meta'},
    )
    role_id = Column(Integer, ForeignKey(Role.role_id, ondelete='RESTRICT'), primary_key=True)
    resource_id = Column(Integer, ForeignKey(Resource.resource_id, ondelete='RESTRICT'), primary_key=True)
    access_level = Column(SmallInteger, nullable=False, server_default='0')
    updated_by = Column(Integer, ForeignKey(User.user_id, ondelete='SET NULL'))
