"""Phase 3: projected RBAC only; do not use as a live authorization guard."""
from collections import defaultdict

from sqlalchemy import select

from app.models.auth import Role, UserRole
from app.models.resources import Resource, RoleResource


def effective_preview(db, user_id):
    rows = list(db.scalars(select(Resource).order_by(Resource.sort_order, Resource.resource_id)))
    roles = {}
    grants = defaultdict(list)
    # Fetch roles and all their grants in one statement; include roles with no grants.
    stmt = (select(Role.role_id, Role.title, RoleResource.resource_id, RoleResource.access_level)
            .join(UserRole, UserRole.role_id == Role.role_id)
            .outerjoin(RoleResource, RoleResource.role_id == Role.role_id)
            .where(UserRole.user_id == user_id).order_by(Role.role_id))
    for role_id, title, resource_id, level in db.execute(stmt):
        roles[role_id] = dict(roleId=role_id, title=title)
        if resource_id is not None and level > 0:
            grants[resource_id].append((level, role_id))

    by_id = {row.resource_id: row for row in rows}
    direct = {rid: max(level for level, _ in entries) for rid, entries in grants.items()}
    decisions = []
    for row in rows:
        rid = row.resource_id
        level = direct.get(rid, 0)
        effective = 0
        blocker = None
        if not row.is_active:
            reason = 'inactive'
        elif not level:
            reason = 'no_grant'
        else:
            reason = 'granted'
            parent_id = row.parent_id
            visited = {rid}
            while parent_id is not None:
                parent = by_id.get(parent_id)
                if parent is None or parent_id in visited or not parent.is_active or not direct.get(parent_id):
                    reason = 'parent_hidden'
                    blocker = parent_id
                    break
                visited.add(parent_id)
                parent_id = parent.parent_id
            if blocker is None:
                effective = level
        decisions.append(dict(resourceId=rid, directLevel=level, effectiveLevel=effective,
                              reason=reason, blockedByResourceId=blocker,
                              sourceRoleIds=[role_id for access, role_id in grants.get(rid, ()) if access == level]))
    return dict(roles=list(roles.values()), decisions=decisions)
