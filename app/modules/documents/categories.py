"""Admin-managed document categories and one-time table setup."""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Column, Index, Integer, MetaData, String, Table, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, ProgrammingError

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
    model_config = ConfigDict(str_strip_whitespace=True)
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


class CategoryOutput(CategoryInput):
    category_id: int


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


def make_router(require_admin, csrf_check):
    router = APIRouter(prefix='/categories', dependencies=[Depends(require_admin)])
    write = [Depends(csrf_check)]

    @router.get('', response_model=list[CategoryOutput])
    def list_categories():
        return execute(select(categories).order_by(categories.c.category_id.desc()), many=True)

    @router.post('', status_code=201, response_model=CategoryOutput, dependencies=write)
    def create_category(payload: CategoryInput):
        return execute(insert(categories).values(**payload.model_dump()).returning(*categories.c))

    @router.put('/{category_id}', response_model=CategoryOutput, dependencies=write)
    def update_category(category_id: int, payload: CategoryInput):
        row = execute(update(categories).where(categories.c.category_id == category_id)
                      .values(**payload.model_dump(exclude_unset=True)).returning(*categories.c))
        if row is None:
            raise HTTPException(404, 'دسته‌بندی پیدا نشد.')
        return row

    @router.delete('/{category_id}', status_code=204, dependencies=write)
    def delete_category(category_id: int):
        row = execute(delete(categories).where(categories.c.category_id == category_id)
                      .returning(categories.c.category_id))
        if row is None:
            raise HTTPException(404, 'دسته‌بندی پیدا نشد.')
        return Response(status_code=204)

    return router


if __name__ == '__main__':
    categories.create(bind=archive_engine, checkfirst=True)
    print('archive_categories table ready')
