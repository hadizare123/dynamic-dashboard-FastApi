from sqlalchemy import Date, bindparam, create_engine, text

from app.models.sys_data_source import SysDataSource
from app.schemas.dashboard_query_parameters import (
    QueryParameterError,
    validate_date_parameters,
)
from app.services.dashboard_query_sql import sql_bind_names
from app.services.datasource_secrets import decrypt_source_password


class QueryExecutionService:
    def execute_query(
            self,
            db_meta,
            query_obj,
            *,
            columns_only=False,
            parameters=None,
    ):
        schema = getattr(query_obj, "parameter_schema", None) or []
        sql = query_obj.sql_text.strip()
        statement = text(sql)
        values = {}

        if schema or parameters is not None:
            if parameters is None:
                raise QueryParameterError("ابتدا تاریخ‌های ویجت را اعمال کنید.")

            values = validate_date_parameters(schema, parameters)

            try:
                names = sql_bind_names(sql)
            except ValueError as exc:
                raise QueryParameterError(str(exc)) from exc

            if names != values.keys():
                raise QueryParameterError(
                    "نام پارامترهای تعریف‌شده با پارامترهای SQL هماهنگ نیست."
                )

            statement = statement.bindparams(
                *(bindparam(name, type_=Date()) for name in values)
            )

        source = (
            db_meta.query(SysDataSource)
            .filter(SysDataSource.source_id == query_obj.source_id)
            .first()
        )

        if not source:
            raise ValueError(f"منبع داده با شناسهٔ {query_obj.source_id} پیدا نشد.")
        if hasattr(source, "is_active") and not source.is_active:
            raise ValueError(f"منبع داده با شناسهٔ {query_obj.source_id} غیرفعال است.")
        if not source.jdbc_url:
            raise ValueError("مقدار jdbc_url برای این منبع داده خالی است.")
        if not source.username:
            raise ValueError("نام کاربری منبع داده خالی است.")

        db_url = source.jdbc_url.removeprefix('jdbc:')
        password = decrypt_source_password(source.password_enc)

        try:
            timeout_seconds = int(getattr(query_obj, "timeout_seconds", None) or 15)
        except (TypeError, ValueError):
            timeout_seconds = 15
        if timeout_seconds <= 0:
            timeout_seconds = 15
        timeout_ms = timeout_seconds * 1000

        pool_min = getattr(source, "pool_min_idle", None) or 2
        pool_max = getattr(source, "pool_max_size", None) or 10

        engine = create_engine(
            db_url,
            connect_args={
                "user": source.username,
                "password": password,
            },
            hide_parameters=True,
            pool_pre_ping=True,
            pool_size=pool_min,
            max_overflow=pool_max - pool_min,
        )

        try:
            with engine.begin() as conn:
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                conn.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))

                with conn.execution_options(stream_results=True).execute(
                        statement, values
                ) as result:
                    columns = list(result.keys())
                    if len(columns) != len(set(columns)):
                        raise ValueError(
                            "نام ستون‌های خروجی تکراری است؛ "
                            "برای هر ستون نام مستعار یکتا تعیین کنید."
                        )

                    rows = (
                        [] if columns_only else [dict(row._mapping) for row in result]
                    )
                    return columns, rows
        finally:
            engine.dispose()