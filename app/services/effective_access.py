"""Shared role-based access calculation; independent of authentication and HTTP."""
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth import Role, UserRole
from app.models.resources import AccessLevel, Resource, RoleResource, allowed_levels


@dataclass(frozen=True)
class Decision:
    resource_id: int
    direct_level: AccessLevel
    effective_level: AccessLevel
    reason: str
    blocked_by_resource_id: int | None
    source_role_ids: tuple[int, ...]

    def as_preview(self):
        return dict(resourceId=self.resource_id, directLevel=int(self.direct_level),
                    effectiveLevel=int(self.effective_level), reason=self.reason,
                    blockedByResourceId=self.blocked_by_resource_id,
                    sourceRoleIds=list(self.source_role_ids))


class EffectiveAccess:
    """A snapshot for one calculation; do not cache across requests."""

    def __init__(self, roles, decisions_by_code):
        self.roles = tuple(roles)
        self._decisions_by_code = dict(decisions_by_code)

    @property
    def decisions(self) -> tuple[Decision, ...]:
        return tuple(self._decisions_by_code.values())

    def decision_for(self, resource_code: str) -> Decision | None:
        return self._decisions_by_code.get(resource_code)

    def level_for(self, resource_code: str) -> AccessLevel:
        decision = self.decision_for(resource_code)
        return decision.effective_level if decision else AccessLevel.HIDDEN


def _evaluate(resources, role_rows) -> EffectiveAccess:
    by_id = {row.resource_id: row for row in resources}
    roles = {}
    grants = defaultdict(list)
    hidden = AccessLevel.HIDDEN
    for role_id, title, resource_id, level in role_rows:
        roles[role_id] = title
        resource = by_id.get(resource_id)
        if resource is not None and level in (AccessLevel.READ_ONLY, AccessLevel.OPEN):
            try:
                valid = level in allowed_levels(resource.resource_type)
            except ValueError:
                valid = False
            if valid:
                grants[resource_id].append((AccessLevel(level), role_id))

    direct = {rid: max(level for level, _ in entries) for rid, entries in grants.items()}
    decisions = {}
    for rid, row in by_id.items():
        level = direct.get(rid, hidden)
        effective = hidden
        blocker = None
        if not row.is_active:
            reason = 'inactive'
        elif level == hidden:
            reason = 'no_grant'
        else:
            visited = {rid}
            parent_id = row.parent_id
            while parent_id is not None:
                parent = by_id.get(parent_id)
                if parent_id in visited or parent is None or not parent.is_active or not direct.get(parent_id):
                    blocker = parent_id
                    break
                visited.add(parent_id)
                parent_id = parent.parent_id
            if blocker is None:
                effective, reason = level, 'granted'
            else:
                reason = 'parent_hidden'
        sources = tuple(sorted(role_id for access, role_id in grants.get(rid, ()) if access == level))
        decisions[row.resource_code] = Decision(rid, level, effective, reason, blocker, sources)
    return EffectiveAccess(roles.items(), decisions)


def calculate_effective_access(db: Session, user_id: int) -> EffectiveAccess:
    """Compute role grants only. Authentication, account status and admin policy are separate."""
    # A single statement gives both sides of the calculation the same DB snapshot.
    # FULL JOIN also keeps resources with no grants and roles with no resources.
    grants = (select(Role.role_id, Role.title, RoleResource.resource_id, RoleResource.access_level)
              .join(UserRole, UserRole.role_id == Role.role_id)
              .outerjoin(RoleResource, RoleResource.role_id == Role.role_id)
              .where(UserRole.user_id == user_id).subquery())
    stmt = (select(Resource, grants.c.role_id, grants.c.title, grants.c.resource_id, grants.c.access_level)
            .select_from(Resource)
            .join(grants, Resource.resource_id == grants.c.resource_id, full=True)
            .order_by(Resource.sort_order, Resource.resource_id, grants.c.role_id))
    resources = {}
    role_rows = []
    for resource, role_id, title, resource_id, level in db.execute(stmt):
        if resource is not None:
            resources[resource.resource_id] = resource
        if role_id is not None:
            role_rows.append((role_id, title, resource_id, level))
    role_rows.sort(key=lambda row: row[0])
    return _evaluate(resources.values(), role_rows)
