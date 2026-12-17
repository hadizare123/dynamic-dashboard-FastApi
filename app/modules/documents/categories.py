"""Admin-managed document categories and one-time table setup."""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Column, Index, Integer, MetaData, String, Table, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, ProgrammingError

from sqlalchemy.orm import Session

from app.Directory.database import get_db
from app.api.v1.auth import current_user
from app.services.archive_category_access import archive_permissions

from .settings import archive_engine

# Keep these stable IDs aligned with the Vue SVG catalog.
_ICON_GROUPS = {
    'identity': 'card civil national picture address contact family marriage military privacy',
    'team': 'department supervisor transfer performance award complaint interview onboarding offboarding committee',
    'employment': 'contract decree amendment promotion renewal termination probation commitment assignment posting',
    'education': 'degree transcript certificate workshop exam hours license plan skills tuition',
    'attendance': 'calendar timesheet annual sick unpaid overtime mission remote shift absence',
    'payroll': 'payslip bonus tax deduction allowance bank loan settlement pension expenses',
    'health': 'medical basic supplementary dependants checkup vaccination fitness emergency medical-cost history',
    'safety': 'protection incident clearance nda discipline evacuation safety-training first-aid inspection access',
    'documents': 'folder correspondence form scan minutes inbox outbox approved confidential archive',
    'equipment': 'asset device accessory delivery return inventory custody replacement damaged keys',
}
ICON_KEYS = frozenset(f'{group}-{key}' for group, keys in _ICON_GROUPS.items() for key in keys.split())

categories = Table(
    'archive_categories', MetaData(),
    Column('category_id', Integer, primary_key=True),
    Column('title', String(150), nullable=False),
    Column('code', String(50), nullable=False),
    Column('icon_key', String(40), nullable=True),
)
Index('uq_archive_categories_code', func.lower(categories.c.code), unique=True)


class CategoryInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    title: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=50)
    icon_key: str | None = Field(default=None, max_length=40)

    @field_validator('icon_key')
    @classmethod
    def known_icon(cls, value):
        if value is not None and value not in ICON_KEYS:
            raise ValueError('شناسهٔ آیکون معتبر نیست.')
        return value

    @field_validator('title', 'code')
    @classmethod
    def no_control_chars(cls, value):
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError('عنوان و کد باید تک‌خطی و بدون نویسهٔ کنترلی باشند.')
        return value


class CategoryPatch(CategoryInput):
    # Omission keeps the value in the database; explicit null is invalid except for icon_key.
    title: str = Field(default='', min_length=1, max_length=150)
    code: str = Field(default='', min_length=1, max_length=50)


def need(levels, key, minimum=2):
    if levels[key] < minimum:
        raise HTTPException(403, 'برای این بخش یا عملیات مجوز کافی ندارید.')


FIELD_KEYS = {'title': 'title', 'code': 'code', 'icon_key': 'icon'}


def project(row, levels, *, editor=False):
    if not editor and not levels['list']:
        return {}
    result = {'category_id': row['category_id']}
    for key, permission in FIELD_KEYS.items():
        if not editor and permission != 'icon':
            permission = f'list.{permission}'
        if levels[permission] and (editor or key != 'icon_key' or levels['list.title']):
            result[key] = row[key]
    return result


def pdf_category_options():
    columns = (categories.c.category_id, categories.c.title, categories.c.code)
    return [dict(row) for row in execute(select(*columns).order_by(categories.c.category_id.desc()), many=True)]


def execute(statement, *, many=False):
    try:
        with archive_engine.begin() as conn:
            rows = conn.execute(statement).mappings()
            return rows.all() if many else rows.one_or_none()
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None) == 'uq_archive_categories_code':
            raise HTTPException(409, 'این کد دسته‌بندی قبلاً ثبت شده است.') from None
        raise
    except ProgrammingError as exc:
        sqlstate = getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', None)
        if sqlstate == '42P01':
            raise HTTPException(503, 'جدول دسته‌بندی هنوز در پایگاه دادهٔ بایگانی ساخته نشده است.') from None
        message = getattr(getattr(exc.orig, 'diag', None), 'message_primary', None) or ''
        if sqlstate == '42703' and 'icon_key' in message:
            raise HTTPException(503, 'ستون آیکون هنوز در جدول دسته‌بندی ساخته نشده است؛ فایل SQL ارتقا را اجرا کنید.') from None
        raise


def make_router(csrf_check):
    router = APIRouter(prefix='/categories')
    write = [Depends(csrf_check)]

    def permissions(actor=Depends(current_user), db: Session = Depends(get_db)):
        levels = archive_permissions(db, actor)['archiveCategoryAccess']
        need(levels, 'form')
        return levels

    @router.get('')
    def list_categories(response: Response, reload: bool = False, levels=Depends(permissions)):
        need(levels, 'list')
        if reload:
            need(levels, 'reload')
        response.headers['Cache-Control'] = 'no-store'
        return [project(row, levels) for row in execute(select(categories).order_by(categories.c.category_id.desc()), many=True)]

    @router.get('/{category_id}')
    def read_category(category_id: int, response: Response, levels=Depends(permissions)):
        need(levels, 'list')
        need(levels, 'update')
        row = execute(select(categories).where(categories.c.category_id == category_id))
        if row is None:
            raise HTTPException(404, 'دسته‌بندی پیدا نشد.')
        response.headers['Cache-Control'] = 'no-store'
        return project(row, levels, editor=True)

    @router.post('', status_code=201, dependencies=write)
    def create_category(payload: CategoryInput, levels=Depends(permissions)):
        need(levels, 'create')
        changes = payload.model_dump(exclude_unset=True)
        for key in changes:
            need(levels, FIELD_KEYS[key])
        row = execute(insert(categories).values(**changes).returning(*categories.c))
        return project(row, levels)

    @router.put('/{category_id}', dependencies=write)
    def update_category(category_id: int, payload: CategoryPatch, levels=Depends(permissions)):
        need(levels, 'update')
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(422, 'برای ذخیره، دست‌کم یک فیلد قابل‌ویرایش بفرستید.')
        for key in changes:
            need(levels, FIELD_KEYS[key])
        row = execute(update(categories).where(categories.c.category_id == category_id)
                      .values(**changes).returning(*categories.c))
        if row is None:
            raise HTTPException(404, 'دسته‌بندی پیدا نشد.')
        return project(row, levels)

    @router.delete('/{category_id}', status_code=204, dependencies=write)
    def delete_category(category_id: int, levels=Depends(permissions)):
        need(levels, 'delete')
        row = execute(delete(categories).where(categories.c.category_id == category_id)
                      .returning(categories.c.category_id))
        if row is None:
            raise HTTPException(404, 'دسته‌بندی پیدا نشد.')
        return Response(status_code=204)

    return router


if __name__ == '__main__':
    categories.create(bind=archive_engine, checkfirst=True)
    print('archive_categories table ready')
