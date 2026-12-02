from sqlalchemy import Boolean, Column, Integer, String, Text, TIMESTAMP, text
from sqlalchemy.orm import declarative_base
from sqlalchemy.dialects.postgresql import JSONB


Base = declarative_base()


class SysDataSource(Base):
    __tablename__ = "sys_data_sources"
    __table_args__ = {"schema": "dashboard_meta"}

    source_id = Column(Integer, primary_key=True, index=True)
    source_key = Column(String(50), nullable=False, unique=True)
    display_name = Column(String(100), nullable=False)
    source_kind = Column(String(20), nullable=False, server_default=text("'DATABASE'"))
    service_key = Column(String(50))
    service_config = Column(JSONB)
    db_type = Column(String(50))
    jdbc_url = Column(Text)
    username = Column(String(100))
    password_enc = Column(Text)
    pool_min_idle = Column(Integer, default=2)
    pool_max_size = Column(Integer, default=10)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP)
