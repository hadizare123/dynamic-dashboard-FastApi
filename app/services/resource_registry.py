import re

from sqlalchemy import select, text

from app.models.resources import Resource
from app.services.resource_catalog import CATALOG


class RegistryConflict(Exception):
    pass


def validate_catalog(catalog):
    seen = set()
    if not catalog:
        raise ValueError('Refusing to synchronize an empty catalog')
    for item in catalog:
        if (item.code in seen or len(item.code) > 200
                or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]*(?:[.][a-zA-Z0-9_-]+)*', item.code)
                or not item.title.strip() or len(item.title) > 160
                or (item.parent is not None and item.parent not in seen)):
            raise ValueError(f'Invalid manifest entry: {item.code}')
        seen.add(item.code)
    return seen


def synchronize_resources(db, catalog=CATALOG):
    """Stage catalog changes; caller owns commit and rollback."""
    codes = validate_catalog(catalog)
    # Serialize writers before reading existing rows. Plain GETs remain available.
    db.execute(text('LOCK TABLE dashboard_meta.app_resources IN SHARE ROW EXCLUSIVE MODE'))
    rows = {row.resource_code: row for row in db.scalars(select(Resource))}
    for item in catalog:
        existing = rows.get(item.code)
        if existing is not None and (not existing.managed_by_registry or existing.resource_type != item.kind.value):
            raise RegistryConflict(item.code)

    counts = dict(created=0, updated=0, reactivated=0, deactivated=0, unchanged=0)
    for item in catalog:
        row = rows.get(item.code)
        values = dict(resource_title=item.title, resource_type=item.kind.value,
                      route_name=item.route, sort_order=item.order,
                      parent_id=rows[item.parent].resource_id if item.parent is not None else None)
        if row is None:
            row = Resource(resource_code=item.code, managed_by_registry=True, is_active=True, **values)
            db.add(row)
            db.flush()
            rows[item.code] = row
            counts['created'] += 1
            continue
        changed = any(getattr(row, key) != value for key, value in values.items())
        if changed or not row.is_active:
            counts['updated' if row.is_active else 'reactivated'] += 1
            for key, value in values.items():
                setattr(row, key, value)
            row.is_active = True
            db.flush()  # Apply reparenting in manifest order for the cycle trigger.
        else:
            counts['unchanged'] += 1
    for code, row in rows.items():
        if code not in codes and row.managed_by_registry and row.is_active:
            row.is_active = False
            counts['deactivated'] += 1
    return counts
