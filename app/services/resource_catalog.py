"""Version-controlled resource manifest; keys must survive UI renames."""
from dataclasses import dataclass

from app.models.resources import ResourceType as Kind


@dataclass(frozen=True)
class Entry:
    code: str
    title: str
    kind: Kind
    parent: str | None = None
    route: str | None = None
    order: int = 0


def node(code, title, kind, parent=None, route=None, order=0):
    return Entry(f'{parent}.{code}' if parent else code, title, kind, parent, route, order)


def items(parent, kind, spec):
    return [node(*pair.split(':', 1), kind, parent, order=i * 10)
            for i, pair in enumerate(spec.split('|'), 1)]


def form(parent, key, title, route, *, order, fields='', actions='', grids=()):
    page = node(key, title, Kind.FORM, parent, route, order)
    yield page
    if fields:
        yield from items(page.code, Kind.FIELD, fields)
    if actions:
        yield from items(page.code, Kind.ACTION, actions)
    for i, (grid_key, grid_title, columns) in enumerate(grids, 1):
        grid = node(grid_key, grid_title, Kind.GRID, page.code, order=i * 10)
        yield grid
        if columns:
            yield from items(grid.code, Kind.COLUMN, columns)


def build_catalog():
    yield node('portal', 'درگاه', Kind.SYSTEM, order=10)
    yield node('settings', 'تنظیمات درگاه', Kind.MENU, 'portal', order=10)
    yield from form('portal.settings', 'users', 'مدیریت کاربران', 'portal-users', order=10,
                    fields='username:نام کاربری|password:تعیین رمز|confirm:تکرار رمز|is_active:حساب فعال|search:جست‌وجوی کاربران',
                    actions='create:ساخت کاربر|update:ذخیره تغییرات کاربر|edit:شروع ویرایش|select:انتخاب کاربر',
                    grids=[('list', 'فهرست کاربران', 'username:نام کاربری|is_active:وضعیت حساب|actions:عملیات')])
    roles = node('roles', 'نقش‌های کاربر', Kind.SECTION, 'portal.settings.users', order=40)
    yield roles
    yield from items(roles.code, Kind.FIELD, 'role:انتخاب نقش')
    yield from items(roles.code, Kind.ACTION, 'assign:تخصیص نقش|update:ویرایش تخصیص|remove:حذف تخصیص|reload:بازخوانی نقش‌ها')
    grid = node('list', 'فهرست نقش‌های کاربر', Kind.GRID, roles.code)
    yield grid
    yield from items(grid.code, Kind.COLUMN, 'title:عنوان نقش|code:کد نقش|actions:عملیات')
    yield from form('portal.settings', 'roles', 'تعریف نقش', 'portal-roles', order=20,
                    fields='title:عنوان نقش|code:کد نقش|description:توضیحات|search:جست‌وجوی نقش',
                    actions='create:ثبت نقش|update:ذخیره تغییرات|edit:شروع ویرایش|delete:حذف نقش|reload:بازخوانی',
                    grids=[('list', 'فهرست نقش‌ها', 'title:عنوان نقش|code:کد نقش|description:توضیحات|actions:عملیات')])

    yield node('archive', 'بایگانی اسناد', Kind.SYSTEM, order=20)
    yield from form('archive', 'documents', 'پرونده‌های پرسنلی', 'documents', order=10,
                    fields='search:جست‌وجوی بایگانی|kind:نوع فایل|personnel_search:جست‌وجوی پرونده',
                    actions='reload:بازخوانی|open:مشاهده سند|open_new_window:بازکردن سند در پنجره جدید',
                    grids=[('files', 'فایل‌های پرسنلی', 'personnel_number:شماره|name:عنوان|tag_code:کد دسته‌بندی|category:دسته‌بندی|inserted_at:تاریخ و زمان درج|user_id:کد کاربر')])
    yield from form('archive', 'settings', 'تنظیمات بایگانی', 'archive-settings', order=20,
                    fields='path:مسیر بایگانی|pdf_path:مسیر PDF', actions='save:ذخیره و همگام‌سازی')
    yield from form('archive', 'categories', 'دسته‌بندی اسناد', 'archive-categories', order=30,
                    fields='code:کد یکتا|title:عنوان|icon:آیکن', actions='create:ثبت دسته‌بندی|update:ویرایش دسته‌بندی|delete:حذف دسته‌بندی|reload:بازخوانی',
                    grids=[('list', 'فهرست دسته‌بندی‌ها', 'title:عنوان|code:کد یکتا')])
    yield from form('archive', 'convert_pdf', 'تبدیل تصاویر به PDF', 'archive-convert-pdf', order=40,
                    fields='folder:پوشه تصاویر', actions='convert:شروع تبدیل|stop:توقف تبدیل')
    yield from form('archive', 'pdf_pending', 'PDFهای آمادهٔ ثبت', 'archive-pdf-pending', order=50,
                    fields='category:انتخاب دسته‌بندی', actions='approve:تأیید و ثبت|reload_categories:بازخوانی دسته‌بندی‌ها')

    yield node('dashboard', 'داشبوردها', Kind.SYSTEM, order=30)
    yield from form('dashboard', 'view', 'مشاهده داشبورد', 'dashboard', order=10)
    yield from form('dashboard', 'create', 'تعریف داشبورد', 'dashboard-create', order=20,
                    fields='dashboard_code:کد داشبورد|title:عنوان|description:توضیحات|is_public:عمومی|layout_type:نوع چیدمان|refresh_rate_sec:فاصله بازخوانی',
                    actions='create:ثبت داشبورد|update:ذخیره تغییرات|edit:شروع ویرایش|delete:حذف داشبورد')
    yield from form('dashboard', 'design', 'طراحی داشبورد', None, order=30,
                    fields='title:عنوان داشبورد|search:جست‌وجوی ویجت|type_filter:نوع ویجت',
                    actions='save:ذخیره طرح|create:داشبورد جدید|add_widget:افزودن ویجت|resize_widget:تغییر محدوده|remove_widget:حذف از داشبورد|add_row:افزودن ردیف')
    query_fields = 'source_id:منبع داده|report_title:عنوان گزارش|description:توضیحات|is_active:فعال|service_report:گزارش سرویس|sql_text:متن کوئری|parameter_name:نام پارامتر|parameter_label:عنوان پارامتر|parameter_required:پارامتر الزامی'
    query_actions = 'create:ثبت کوئری|update:ذخیره تغییرات|edit:شروع ویرایش|delete:حذف کوئری|builder:بازکردن بوم کوئری|add_parameter:افزودن پارامتر|remove_parameter:حذف پارامتر'
    yield from form('dashboard', 'settings', 'تنظیمات داشبورد', 'dashboard-settings', order=40,
                    fields=query_fields, actions=query_actions)
    yield from form('dashboard', 'data_sources', 'تنظیمات منابع داده', 'data-sources', order=50,
                    fields=query_fields, actions=query_actions)
    yield from form('dashboard', 'canvas', 'بوم کوئری', 'dashboard-query-canvas', order=60,
                    fields='schema:اسکیما|search:جست‌وجوی جدول یا ویو|show_all:نمایش همه جدول‌ها و ویوها|sql:متن کوئری|distinct:حذف ردیف تکراری|group:گروه‌بندی|having:شرط گروه‌بندی|order:مرتب‌سازی',
                    actions='reload:بازخوانی|add_relation:افزودن جدول یا ویو|remove_relation:حذف جدول یا ویو|clear:پاک‌کردن بوم|run_query:اجرای کوئری|apply_sql:انتقال SQL به فرم|restore_sql:بازگشت به SQL بوم',
                    grids=[('preview', 'خروجی کوئری', '')])
    yield from form('dashboard', 'widgets', 'تنظیمات ویجت', 'WidgetSettings', order=70,
                    fields='title:عنوان ویجت|type:نوع ویجت|source:منبع داده|query:کوئری|dashboards:داشبوردها|visible:نمایش ویجت|order:ترتیب|grid_x:موقعیت X|grid_y:موقعیت Y|grid_width:عرض|grid_height:ارتفاع|column_title:عنوان ستون|sample_dates:تاریخ نمونه|metric_column:ستون شاخص|metric_operation:عملیات شاخص|metric_color:رنگ شاخص|metric_unit:واحد شاخص',
                    actions='create:ثبت ویجت|update:ذخیره تغییرات|edit:شروع ویرایش|delete:حذف ویجت|read_columns:خواندن ستون‌ها|reload:بازخوانی',
                    grids=[('excel_preview', 'پیش‌نمایش Excel', '')])


CATALOG = tuple(build_catalog())
