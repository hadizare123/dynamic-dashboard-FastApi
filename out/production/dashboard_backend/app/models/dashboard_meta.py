from sqlalchemy import Column, Integer, String, Boolean, Text, DateTime, func, ForeignKey
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.dialects.postgresql import JSONB

Base = declarative_base()

class SysDashboard(Base):
    __tablename__ = "sys_dashboards"
    __table_args__ = {"schema": "dashboard_meta"}

    dashboard_id = Column(Integer, primary_key=True)
    dashboard_code = Column(String(50), nullable=False, unique=True)
    title = Column(String(100), nullable=False)
    description = Column(Text)
    icon_name = Column(String(50), default="ph-squares-four")
    layout_type = Column(String(50), default="GRID")
    refresh_rate_sec = Column(Integer, default=0)
    theme_config = Column(JSONB, default={"bg": "#17151C", "accent": "#AAA2B3", "card_bg": "#292531"})
    is_public = Column(Boolean, default=True)
    created_by = Column(String(100), default="admin")
    # اصلاح شده:
    created_at = Column("created_at", DateTime, server_default=func.now())
    updated_at = Column("updated_at", DateTime, server_default=func.now(), onupdate=func.now())

class SysDashboardWidget(Base):
    __tablename__ = "sys_dashboard_widgets"
    __table_args__ = {"schema": "dashboard_meta"}

    widget_id = Column(Integer, primary_key=True)
    placements = relationship("DashboardWidgetPlacement", cascade="all, delete-orphan")
    query_id = Column(Integer, nullable=True)
    excel_table = Column(JSONB(none_as_null=True), nullable=True)
    widget_title = Column(String(150))
    widget_type = Column(String(50), nullable=False)
    grid_pos_x = Column(Integer, default=0)
    grid_pos_y = Column(Integer, default=0)
    grid_width = Column(Integer, default=6)
    grid_height = Column(Integer, default=4)
    widget_props = Column(JSONB, default=dict)
    column_titles = Column(JSONB, nullable=False, default=dict, server_default='{}')
    sort_order = Column(Integer, default=0)
    is_visible = Column("is_visible", Boolean, default=True)
    # اصلاح شده:
    created_at = Column("created_at", DateTime, server_default=func.now())

class DashboardWidgetPlacement(Base):
    __tablename__ = "dashboard_widget_placements"
    __table_args__ = {"schema": "dashboard_meta"}
    dashboard_id = Column(Integer, ForeignKey("dashboard_meta.sys_dashboards.dashboard_id", ondelete="CASCADE"), primary_key=True)
    widget_id = Column(Integer, ForeignKey("dashboard_meta.sys_dashboard_widgets.widget_id", ondelete="CASCADE"), primary_key=True)
    grid_pos_x = Column(Integer, nullable=False, default=0)
    grid_pos_y = Column(Integer, nullable=False, default=0)
    grid_width = Column(Integer, nullable=False, default=6)
    grid_height = Column(Integer, nullable=False, default=4)
    sort_order = Column(Integer, nullable=False, default=0)
    is_visible = Column(Boolean, nullable=False, default=True)


class SysDashboardQuery(Base):
    __tablename__ = "sys_dashboard_queries"
    __table_args__ = {"schema": "dashboard_meta"}

    query_id = Column(Integer, primary_key=True)
    category_id = Column(Integer)
    source_id = Column(Integer, nullable=False)
    report_title = Column(String(255), nullable=False)
    description = Column(Text)
    sql_text = Column(Text, nullable=False)
    parameter_schema = Column(JSONB, nullable=False, default=list, server_default="[]")
    is_active = Column("is_active", Boolean, default=True)
    # اصلاح شده:
    created_at = Column("created_at", DateTime, server_default=func.now())
