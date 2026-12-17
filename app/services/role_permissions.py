"""Adapt the shared access engine to the existing admin preview response."""
from app.services.effective_access import calculate_effective_access


def effective_preview(db, user_id):
    access = calculate_effective_access(db, user_id)
    return dict(roles=[dict(roleId=role_id, title=title) for role_id, title in access.roles],
                decisions=[decision.as_preview() for decision in access.decisions])
