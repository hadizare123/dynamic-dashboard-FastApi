import json
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.api.v1.auth import csrf_check, current_user, require_admin, require_system
from app.Directory.database import get_db
from app.models.auth import User
from app.models.dashboard_meta import SysDashboard, SysDashboardQuery, SysDashboardWidget
from app.models.dashboard_meta import DashboardWidgetPlacement as Placement
from app.schemas.dashboard_query_parameters import DateParameterRequest, QueryParameterError
from app.services.QueryExecutionService import QueryExecutionService
from app.services.widget_excel import ExcelImportError, ExcelTable, MAX_FILE, read_excel_table

router = APIRouter(dependencies=[Depends(require_system("dashboard"))])
logger = logging.getLogger(__name__)
_ADMIN = [Depends(require_admin), Depends(csrf_check)]


# ==========================================
# Pydantic Schemas
# ==========================================
class DashboardCreateRequest(BaseModel):
    dashboard_code: str = Field(..., min_length=1, max_length=50, description="کد یکتای داشبورد")
    title: str = Field(..., min_length=1, max_length=100, description="عنوان داشبورد")
    description: Optional[str] = None
    icon_name: Optional[str] = Field(default="ph-squares-four", max_length=50)
    layout_type: Optional[str] = Field(default="GRID", max_length=50)
    refresh_rate_sec: Optional[int] = Field(default=0, ge=0)
    theme_config: Optional[str] = None
    is_public: Optional[bool] = True
    created_by: Optional[str] = Field(default="admin", max_length=100)


class DashboardUpdateRequest(BaseModel):
    dashboard_code: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    icon_name: Optional[str] = Field(default=None, max_length=50)
    layout_type: str = Field(default="GRID", min_length=1, max_length=50)
    refresh_rate_sec: int = Field(default=0, ge=0)
    is_public: bool = True


# ==========================================
# Helpers / Serializers
# ==========================================
def _readable_dashboard(db: Session, dashboard_id: int, user: User):
    dashboard = db.get(SysDashboard, dashboard_id)
    if dashboard is None or (dashboard.is_public is not True and not user.is_admin):
        raise HTTPException(404, "داشبورد پیدا نشد.")
    return dashboard


def _parse_json_object(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _serialize_dashboard(d):
    return {
        "dashboardId": d.dashboard_id,
        "dashboardCode": d.dashboard_code,
        "title": d.title,
        "description": d.description,
        "iconName": d.icon_name,
        "layoutType": d.layout_type,
        "refreshRateSec": d.refresh_rate_sec,
        "themeConfig": _parse_json_object(d.theme_config),
        "isPublic": d.is_public,
        "createdBy": d.created_by,
        "createdAt": getattr(d, "created_at", None) or getattr(d, "createdAt", None),
        "updatedAt": getattr(d, "updated_at", None) or getattr(d, "updatedAt", None),
    }


def _serialize_widget(w, placement=None):
    layout = placement or w
    return {
        "widgetId": w.widget_id,
        "dashboardIds": [p.dashboard_id for p in w.placements],
        "placements": [{"dashboardId": p.dashboard_id, "gridPosX": p.grid_pos_x,
                        "gridPosY": p.grid_pos_y, "gridWidth": p.grid_width,
                        "gridHeight": p.grid_height} for p in w.placements],
        "queryId": w.query_id,
        "dataSource": "EXCEL" if w.query_id is None else "QUERY",
        "widgetTitle": w.widget_title,
        "widgetType": w.widget_type,
        "gridPosX": layout.grid_pos_x,
        "gridPosY": layout.grid_pos_y,
        "gridWidth": layout.grid_width,
        "gridHeight": layout.grid_height,
        "widgetProps": _parse_json_object(w.widget_props),
        "columnTitles": w.column_titles or {},
        "sortOrder": layout.sort_order,
        "isVisible": w.is_visible and layout.is_visible,
        "createdAt": getattr(w, "created_at", None) or getattr(w, "createdAt", None),
    }


def _handle_create_dashboard(payload: DashboardCreateRequest, db: Session):
    clean_code = payload.dashboard_code.strip()
    clean_title = payload.title.strip()

    if not clean_code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="کد داشبورد نمی‌تواند خالی باشد.",
        )
    if not clean_title:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="عنوان داشبورد نمی‌تواند خالی باشد.",
        )

    # بررسی تکراری نبودن کد قبل از insert
    existing = db.query(SysDashboard).filter(SysDashboard.dashboard_code == clean_code).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"داشبوردی با کد '{clean_code}' از قبل ثبت شده است.",
        )

    # مقداردهی به تم پیش‌فرض در صورت خالی بودن
    default_theme = '{"bg": "#17151C", "accent": "#AAA2B3", "card_bg": "#292531"}'
    theme_val = payload.theme_config if payload.theme_config else default_theme

    new_dashboard = SysDashboard(
        dashboard_code=clean_code,
        title=clean_title,
        description=payload.description,
        icon_name=payload.icon_name or "ph-squares-four",
        layout_type=payload.layout_type or "GRID",
        refresh_rate_sec=payload.refresh_rate_sec if payload.refresh_rate_sec is not None else 0,
        theme_config=theme_val,
        is_public=True if payload.is_public is None else payload.is_public,
        created_by=payload.created_by or "admin",
    )

    try:
        db.add(new_dashboard)
        db.commit()
        db.refresh(new_dashboard)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="کد داشبورد تکراری است.",
        )
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"خطای پایگاه داده در ثبت داشبورد: {str(exc)}",
        )

    return _serialize_dashboard(new_dashboard)


# ==========================================
# Endpoints
# ==========================================

# هر دو مسیر پوشش داده شده‌اند تا اگر روتر با prefix="/dashboards" یا بدون پیشوند include شده باشد، 404 ندهد:
@router.post("/", status_code=status.HTTP_201_CREATED, dependencies=_ADMIN)
@router.post("/dashboards", status_code=status.HTTP_201_CREATED, dependencies=_ADMIN)
def create_dashboard_endpoint(payload: DashboardCreateRequest, db: Session = Depends(get_db)):
    return _handle_create_dashboard(payload, db)


@router.put("/dashboards/{dashboard_id}", dependencies=_ADMIN)
def update_dashboard_endpoint(
        dashboard_id: int, payload: DashboardUpdateRequest, db: Session = Depends(get_db)
):
    dashboard = db.query(SysDashboard).filter(SysDashboard.dashboard_id == dashboard_id).first()
    if dashboard is None:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    clean_code = payload.dashboard_code.strip()
    clean_title = payload.title.strip()
    if not clean_code or not clean_title:
        raise HTTPException(status_code=422, detail="کد و عنوان داشبورد نمی‌توانند خالی باشند.")

    duplicate = db.query(SysDashboard).filter(
        SysDashboard.dashboard_code == clean_code,
        SysDashboard.dashboard_id != dashboard_id,
        ).first()
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="کد داشبورد تکراری است.")

    changes = payload.model_dump(exclude_unset=True)
    changes.update(dashboard_code=clean_code, title=clean_title)
    if dashboard.layout_type == "ADVANCED":
        changes.pop("layout_type", None)
    for key, value in changes.items():
        setattr(dashboard, key, value)

    try:
        db.commit()
        db.refresh(dashboard)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="کد داشبورد تکراری است.")
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="خطا در ذخیره تغییرات داشبورد.")

    return _serialize_dashboard(dashboard)


@router.delete("/dashboards/{dashboard_id}", dependencies=_ADMIN)
def delete_dashboard_endpoint(dashboard_id: int, db: Session = Depends(get_db)):
    dashboard = db.query(SysDashboard).filter(SysDashboard.dashboard_id == dashboard_id).first()
    if dashboard is None:
        raise HTTPException(status_code=404, detail="داشبورد پیدا نشد.")

    try:
        # Widgets belong to this dashboard; shared queries and data sources remain.
        db.query(Placement).filter(
            Placement.dashboard_id == dashboard_id
        ).delete(synchronize_session=False)
        db.delete(dashboard)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="داشبورد به اطلاعات دیگری وابسته است و حذف نشد.")
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="خطا در حذف داشبورد.")

    return {"ok": True, "deleted_dashboard_id": dashboard_id}


@router.get("/dashboards/list")
def list_dashboards(db: Session = Depends(get_db), user: User = Depends(current_user)):
    dashboards = db.query(SysDashboard)
    if not user.is_admin:
        dashboards = dashboards.filter(SysDashboard.is_public.is_(True))

    return [
        {
            "dashboard_id": d.dashboard_id,
            "dashboard_code": d.dashboard_code,
            "title": d.title,
            "description": d.description,
            "layout_type": d.layout_type,
            "icon_name": d.icon_name,
            "refresh_rate_sec": d.refresh_rate_sec,
            "is_public": d.is_public,
        }
        for d in dashboards.order_by(SysDashboard.dashboard_id.desc()).all()
    ]


@router.get("/dashboards/{dashboard_id}")
def get_dashboard_full_details(
        dashboard_id: int,
        response: Response,
        db: Session = Depends(get_db),
        user: User = Depends(current_user),
):
    dashboard = _readable_dashboard(db, dashboard_id, user)
    response.headers["Cache-Control"] = "no-store"

    widgets = db.query(SysDashboardWidget, Placement).join(Placement, Placement.widget_id == SysDashboardWidget.widget_id).filter(Placement.dashboard_id == dashboard_id).order_by(Placement.sort_order.asc(), Placement.widget_id).all()

    query_service = QueryExecutionService()
    widgets_response = []

    for widget, placement in widgets:
        w_res = {
            "widget": _serialize_widget(widget, placement),
            "data": [],
            "columns": [],
            "status": "OK"
        }

        if widget.is_visible is False or placement.is_visible is False:
            w_res["status"] = "HIDDEN"
            widgets_response.append(w_res)
            continue

        if widget.query_id is None and widget.excel_table is not None:
            try:
                table = ExcelTable.model_validate(widget.excel_table)
                w_res["columns"], w_res["data"] = table.grid()
                w_res["widget"]["columnTitles"] = dict(zip(w_res["columns"], table.headers)) | w_res["widget"]["columnTitles"]
            except ValueError:
                logger.error("Invalid Excel table for widget %s", widget.widget_id)
                w_res["status"] = "ERROR"
                w_res["error"] = "دادهٔ اکسل این ویجت معتبر نیست."
            widgets_response.append(w_res)
            continue

        if not widget.query_id:
            w_res["status"] = "NO_QUERY"
            widgets_response.append(w_res)
            continue

        try:
            # ⭐ مهم: خواندن کوئری و اجرای آن داخل یک try-except امن قرار گیرد
            query_obj = db.query(SysDashboardQuery).filter(SysDashboardQuery.query_id == widget.query_id).first()
            if not query_obj:
                w_res["status"] = "NO_QUERY"
            elif not query_obj.is_active:
                w_res["status"] = "INACTIVE"
            elif query_obj.parameter_schema:
                w_res["status"] = "NEEDS_PARAMETERS"
                w_res["parameterSchema"] = query_obj.parameter_schema
            else:
                w_res["columns"], w_res["data"] = query_service.execute_query(db, query_obj)
        except Exception as e:
            # 🔴 هر خطایی داد (چه در lookup و چه در execute)، تراکنش فوری ریست شود
            db.rollback()
            import traceback
            traceback.print_exc()

            w_res["status"] = "ERROR"
            w_res["error"] = str(e)

        widgets_response.append(w_res)

    return {"dashboard": _serialize_dashboard(dashboard), "widgets": widgets_response}


@router.post("/dashboards/{dashboard_id}/widgets/{widget_id}/data", dependencies=[Depends(csrf_check)])
def load_parameterized_widget_data(
        dashboard_id: int,
        widget_id: int,
        payload: DateParameterRequest,
        response: Response,
        db: Session = Depends(get_db),
        user: User = Depends(current_user),
):
    _readable_dashboard(db, dashboard_id, user)
    widget = (
        db.query(SysDashboardWidget)
        .join(Placement, Placement.widget_id == SysDashboardWidget.widget_id)
        .filter(
            Placement.dashboard_id == dashboard_id,
            Placement.widget_id == widget_id,
            Placement.is_visible.is_(True),
            SysDashboardWidget.is_visible.is_(True),
            )
        .one_or_none()
    )
    if widget is None:
        raise HTTPException(404, "ویجت قابل نمایش در این داشبورد پیدا نشد.")

    if widget.query_id is None:
        raise HTTPException(409, "این ویجت از منبع اکسل استفاده می‌کند و پارامتر تاریخ ندارد.")
    query = db.get(SysDashboardQuery, widget.query_id)
    if query is None or not query.is_active:
        raise HTTPException(409, "کوئری این ویجت دیگر فعال نیست.")
    if not query.parameter_schema:
        raise HTTPException(409, "کوئری ویجت پارامتر تاریخ ندارد؛ داشبورد را بروزرسانی کنید.")

    try:
        columns, rows = QueryExecutionService().execute_query(db, query, parameters=payload.parameters)
    except QueryParameterError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("Query execution failed for widget %s on dashboard %s", widget_id, dashboard_id)
        raise HTTPException(500, "اجرای کوئری ویجت ناموفق بود.") from exc

    response.headers["Cache-Control"] = "no-store"
    return {"columns": columns, "data": rows, "status": "OK"}


# Widget administration uses the same router and database session as dashboards.


class WidgetWriteRequest(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    dashboard_ids: list[int] = Field(default_factory=list)
    query_id: int | None = Field(default=None, gt=0)
    excel_table: ExcelTable | None = None
    widget_title: str = Field(min_length=1, max_length=150)
    widget_type: Literal['TABLE', 'KPI', 'CHART_BAR', 'CHART_LINE', 'CHART_PIE'] = 'TABLE'
    grid_pos_x: int = Field(default=0, ge=0, le=11)
    grid_pos_y: int = Field(default=0, ge=0)
    grid_width: int = Field(default=6, ge=1, le=12)
    grid_height: int = Field(default=4, ge=1)
    widget_props: dict = Field(default_factory=dict)
    column_titles: dict[str, str] = Field(default_factory=dict)
    sort_order: int = 0
    is_visible: bool = True

    @field_validator('widget_title')
    @classmethod
    def validate_title(cls, value):
        value = value.strip()
        if not value:
            raise ValueError('عنوان ویجت نمی‌تواند خالی باشد.')
        return value

    @model_validator(mode='after')
    def validate_grid(self):
        if self.grid_pos_x + self.grid_width > 12:
            raise ValueError('موقعیت و عرض ویجت از ۱۲ ستون بیشتر است.')
        return self


def _widget_or_404(widget_id, db):
    widget = db.query(SysDashboardWidget).filter(SysDashboardWidget.widget_id == widget_id).first()
    if widget is None:
        raise HTTPException(status_code=404, detail='ویجت پیدا نشد.')
    return widget


def _widget_values(payload, db, existing=None):
    if any(db.get(SysDashboard, ident) is None for ident in payload.dashboard_ids):
        raise HTTPException(status_code=422, detail='داشبورد انتخاب‌شده پیدا نشد.')
    if payload.excel_table is not None:
        if payload.widget_type != 'TABLE' or payload.query_id is not None:
            raise HTTPException(422, 'اکسل فقط برای ویجت جدول و بدون کوئری مجاز است.')
        keys = {f'c{index}' for index in range(1, len(payload.excel_table.headers) + 1)}
        if not payload.column_titles.keys() <= keys:
            raise HTTPException(422, 'عنوان ستون با ستون‌های فایل اکسل مطابقت ندارد.')
    else:
        if payload.query_id is None:
            raise HTTPException(422, 'کوئری یا فایل اکسل را انتخاب کنید.')
        query = db.get(SysDashboardQuery, payload.query_id)
        if query is None:
            raise HTTPException(status_code=422, detail='کوئری انتخاب‌شده پیدا نشد.')
        if not query.is_active and (existing is None or existing.query_id != payload.query_id):
            raise HTTPException(status_code=422, detail='یک کوئری فعال انتخاب کنید.')
    values = payload.model_dump(exclude={'dashboard_ids'})
    if existing and 'column_titles' not in payload.model_fields_set and payload.query_id is not None and existing.query_id == payload.query_id:
        values.pop('column_titles')
    return values


def _sync_placements(widget, payload):
    if 'dashboard_ids' not in payload.model_fields_set:
        return
    desired = set(payload.dashboard_ids)
    widget.placements[:] = [p for p in widget.placements if p.dashboard_id in desired]
    current = {p.dashboard_id for p in widget.placements}
    for ident in desired - current:
        widget.placements.append(Placement(dashboard_id=ident,
                                           grid_pos_x=widget.grid_pos_x, grid_pos_y=widget.grid_pos_y,
                                           grid_width=widget.grid_width, grid_height=widget.grid_height,
                                           sort_order=widget.sort_order, is_visible=True))


def _commit_widget(db, widget=None):
    try:
        db.commit()
        if widget is not None:
            db.refresh(widget)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='عملیات به دلیل وابستگی اطلاعات انجام نشد.')
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail='خطا در ذخیره اطلاعات ویجت.')


@router.get('/api/admin/dashboard/widgets/dashboards')
def list_widget_dashboards(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return list_dashboards(db, user)


class DesignTile(BaseModel):
    id: int = Field(gt=0)
    x: int = Field(ge=0, lt=12)
    y: int = Field(ge=0)
    width: int = Field(ge=1, le=12)
    height: int = Field(ge=1)


class DesignWrite(BaseModel):
    dashboard_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=100)
    tiles: list[DesignTile]
    original_ids: list[int] = Field(default_factory=list)


@router.post('/api/admin/dashboard/design', dependencies=_ADMIN)
def save_design(payload: DesignWrite, db: Session = Depends(get_db)):
    from uuid import uuid4
    tiles = payload.tiles
    ids = {tile.id for tile in tiles}
    if not payload.title.strip() or len(ids) != len(tiles):
        raise HTTPException(422, 'عنوان یا فهرست ویجت‌ها معتبر نیست.')
    for index, tile in enumerate(tiles):
        if tile.x + tile.width > 12 or any(
                tile.x < other.x + other.width and other.x < tile.x + tile.width
                and tile.y < other.y + other.height and other.y < tile.y + tile.height
                for other in tiles[:index]
        ):
            raise HTTPException(422, 'محدودهٔ ویجت‌ها باید جدا و داخل شبکه باشد.')
    if payload.dashboard_id is None:
        dashboard = SysDashboard(dashboard_code='design-' + uuid4().hex, layout_type='ADVANCED')
        db.add(dashboard)
    else:
        dashboard = db.query(SysDashboard).filter_by(dashboard_id=payload.dashboard_id, layout_type='ADVANCED').with_for_update().first()
        if dashboard is None:
            raise HTTPException(404, 'طراحی پیدا نشد.')
    dashboard.title = payload.title.strip()
    db.flush()
    rows = db.query(Placement).filter_by(dashboard_id=dashboard.dashboard_id).with_for_update().all()
    current = {row.widget_id for row in rows}
    available = {row.widget_id: row for row in rows}
    existing_ids = {row.widget_id for row in db.query(SysDashboardWidget).filter(SysDashboardWidget.widget_id.in_(ids))}
    if current != set(payload.original_ids) or not ids.issubset(existing_ids):
        raise HTTPException(409, 'فهرست ویجت‌ها تغییر کرده؛ طراحی را دوباره باز کنید.')
    for widget_id in current - ids:
        db.delete(available[widget_id])
    for tile in tiles:
        row = available.get(tile.id)
        if row is None:
            row = Placement(widget_id=tile.id, dashboard_id=dashboard.dashboard_id)
            db.add(row)
        row.grid_pos_x, row.grid_pos_y = tile.x, tile.y
        row.grid_width, row.grid_height = tile.width, tile.height
    _commit_widget(db)
    return {'dashboardId': dashboard.dashboard_id}


@router.post('/api/admin/dashboard/widgets/excel-preview', dependencies=_ADMIN)
async def preview_widget_excel(request: Request):
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_FILE:
            raise HTTPException(413, 'حداکثر حجم فایل اکسل ۲ مگابایت است.')
        contents.extend(chunk)
    try:
        return await run_in_threadpool(read_excel_table, bytes(contents))
    except ExcelImportError as exc:
        raise HTTPException(422, str(exc)) from None
    except ValueError:
        raise HTTPException(422, 'داده‌های فایل اکسل معتبر نیستند یا از حد مجاز بیشترند.') from None
    except Exception:
        raise HTTPException(422, 'فایل اکسل معتبر یا قابل خواندن نیست.') from None


@router.get('/api/admin/dashboard/widgets/{widget_id}/excel', dependencies=_ADMIN)
def get_widget_excel(widget_id: int, response: Response, db: Session = Depends(get_db)):
    widget = _widget_or_404(widget_id, db)
    if widget.excel_table is None:
        raise HTTPException(404, 'برای این ویجت فایل اکسل ثبت نشده است.')
    response.headers['Cache-Control'] = 'no-store'
    return widget.excel_table


@router.get('/api/admin/dashboard/widgets', dependencies=_ADMIN)
def list_widgets(db: Session = Depends(get_db)):
    widgets = db.query(SysDashboardWidget).options(defer(SysDashboardWidget.excel_table)).order_by(SysDashboardWidget.widget_id.desc()).all()
    return [_serialize_widget(widget) for widget in widgets]


@router.post('/api/admin/dashboard/widgets', status_code=201, dependencies=_ADMIN)
def create_widget(payload: WidgetWriteRequest, db: Session = Depends(get_db)):
    widget = SysDashboardWidget(**_widget_values(payload, db))
    db.add(widget)
    _sync_placements(widget, payload)
    _commit_widget(db, widget)
    return _serialize_widget(widget)


@router.put('/api/admin/dashboard/widgets/{widget_id}', dependencies=_ADMIN)
def update_widget(widget_id: int, payload: WidgetWriteRequest, db: Session = Depends(get_db)):
    widget = _widget_or_404(widget_id, db)
    for key, value in _widget_values(payload, db, existing=widget).items():
        setattr(widget, key, value)
    _sync_placements(widget, payload)
    _commit_widget(db, widget)
    return _serialize_widget(widget)


@router.delete('/api/admin/dashboard/widgets/{widget_id}', dependencies=_ADMIN)
def delete_widget(widget_id: int, db: Session = Depends(get_db)):
    widget = _widget_or_404(widget_id, db)
    db.delete(widget)
    _commit_widget(db)
    return {'ok': True, 'deleted_widget_id': widget_id}
