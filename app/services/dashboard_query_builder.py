"""Read source metadata for the dashboard query canvas without querying report rows."""

import re
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Boolean, Date, DateTime, Enum, Integer, Numeric, String, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import quoted_name

from app.services.database_source import source_engine


_PERSIAN_TEXT = re.compile(r'[\u0621-\u063a\u0641-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc]')
_SUPPORTED_DIALECTS = {"postgresql", "oracle", "mssql"}
_SYSTEM_SCHEMAS = {
    "postgresql": {"information_schema", "pg_catalog"},
    "mssql": {"information_schema", "sys", "guest"},
    "oracle": {"sys", "system", "xdb", "outln", "dbsnmp", "audsys", "ctxsys", "mdsys", "ords_metadata"},
}


class BuilderError(ValueError):
    pass


def _printable(value):
    return all(c.isprintable() or c in "\u200c\u200d" for c in value)


def _identifier_ok(name):
    # TextClause sees named binds even inside identifiers; do not offer names containing ':' or '\\'.
    return 0 < len(name) <= 256 and _printable(name) and ":" not in name and "\\" not in name


def _column_kind(sql_type, dialect):
    if isinstance(sql_type, Boolean):
        return "other"
    if isinstance(sql_type, (Integer, Numeric)):
        return "number"
    if isinstance(sql_type, DateTime):
        return "datetime"
    if isinstance(sql_type, Date):
        return "date"
    if isinstance(sql_type, String) and not isinstance(sql_type, Enum):
        if dialect == "oracle" and sql_type.__class__.__name__.upper() in {"CLOB", "NCLOB", "LONG"}:
            return "other"
        if dialect == "mssql" and sql_type.__class__.__name__.upper() in {"TEXT", "NTEXT"}:
            return "other"
        return "text"
    return "other"


def _display_comment(value):
    if not isinstance(value, str):
        return None
    # Keep labels single-line and discard controls while preserving Persian ZWNJ.
    clean = ''.join(c for c in ' '.join(value.split()) if c.isprintable() or c in '\u200c\u200d')[:500]
    return clean if _PERSIAN_TEXT.search(clean) else None


@dataclass(frozen=True)
class Relation:
    name: str
    kind: str


@dataclass(frozen=True)
class Column:
    name: str
    kind: str


class Catalog:
    def __init__(self, inspector, dialect):
        self.inspector = inspector
        self.dialect = dialect

    def schemas(self):
        names = [name for name in self.inspector.get_schema_names()
                 if _identifier_ok(name) and name.casefold() not in _SYSTEM_SCHEMAS[self.dialect]
                 and not (self.dialect == "postgresql" and name.casefold().startswith("pg_"))]
        return sorted(names, key=str.casefold)

    def schema(self, name):
        actual = next((schema for schema in self.schemas() if schema == name), None)
        if actual is None:
            raise BuilderError("Schema انتخاب‌شده پیدا نشد؛ فهرست را بازخوانی کنید.")
        return actual

    def _reflection_schema(self, name):
        # Without this flag, SQL Server treats an embedded dot as a database separator.
        return quoted_name(name, quote=True) if self.dialect == "mssql" else name

    def relations(self, schema):
        actual_schema = self._reflection_schema(self.schema(schema))
        names = {name: Relation(name, "table") for name in self.inspector.get_table_names(schema=actual_schema)
                 if _identifier_ok(name)}
        for name in self.inspector.get_view_names(schema=actual_schema):
            if _identifier_ok(name):
                names.setdefault(name, Relation(name, "view"))
        materialized_views = getattr(self.inspector, "get_materialized_view_names", None)
        if self.dialect in {"postgresql", "oracle"} and materialized_views is not None:
            try:
                views = materialized_views(schema=actual_schema)
            except NotImplementedError:
                views = []
            for name in views:
                if _identifier_ok(name):
                    names.setdefault(name, Relation(name, "materialized_view"))
        return sorted(names.values(), key=lambda relation: relation.name.casefold())

    def _relation_comment(self, schema, relation):
        try:
            if self.dialect == 'mssql' and relation.kind == 'view':
                # SQLAlchemy's get_table_comment requests the TABLE level, not VIEW.
                return self.inspector.bind.execute(text('''
                    SELECT CONVERT(nvarchar(4000), ep.value)
                    FROM sys.extended_properties AS ep
                    JOIN sys.views AS v ON v.object_id = ep.major_id
                    JOIN sys.schemas AS s ON s.schema_id = v.schema_id
                    WHERE ep.class = 1 AND ep.minor_id = 0 AND ep.name = 'MS_Description'
                      AND s.name = :schema_name AND v.name = :view_name
                '''), {'schema_name': schema, 'view_name': relation.name}).scalar()
            get_comment = getattr(self.inspector, 'get_table_comment', None)
            if get_comment is not None:
                return get_comment(relation.name, schema=schema).get('text')
        except (NotImplementedError, SQLAlchemyError):
            # Missing or inaccessible descriptions must not hide usable columns.
            return None

    def _foreign_keys(self, schema, relation, column_names):
        if relation.kind != 'table':
            return []
        try:
            if self.dialect == 'postgresql':
                # Force pg_get_constraintdef to qualify references to user schemas,
                # including cross-schema references into the connection's default schema.
                self.inspector.bind.exec_driver_sql('SET LOCAL search_path TO pg_catalog')
            reflected = self.inspector.get_foreign_keys(relation.name, schema=schema)
        except (AttributeError, NotImplementedError, SQLAlchemyError):
            return []
        keys = []
        for fk in reflected:
            local = fk.get('constrained_columns') or []
            remote = fk.get('referred_columns') or []
            target = fk.get('referred_table')
            owner = fk.get('referred_schema') or (schema if self.dialect != 'postgresql' else None)
            if not owner or not target or not _identifier_ok(owner) or not _identifier_ok(target):
                continue
            if not local or len(local) != len(remote) or any(name not in column_names for name in local):
                continue
            if any(not name or not _identifier_ok(name) for name in remote):
                continue
            keys.append({'schema': owner, 'relation': target, 'columns': local, 'referred_columns': remote})
        return keys

    def _reflect_columns(self, schema, relation):
        actual_schema = self.schema(schema)
        actual_relation = next((item for item in self.relations(actual_schema) if item.name == relation), None)
        if actual_relation is None:
            raise BuilderError("جدول یا ویوی انتخاب‌شده در این Schema پیدا نشد.")
        reflected_schema = self._reflection_schema(actual_schema)
        reflected = [row for row in self.inspector.get_columns(actual_relation.name, schema=reflected_schema)
                     if _identifier_ok(row['name'])]
        return actual_schema, actual_relation, reflected_schema, reflected

    def _sql_name(self, name):
        if self.dialect == 'oracle':
            return str(self.inspector.bind.dialect.denormalize_name(name))
        return str(name)

    def query_relation(self, schema, relation):
        actual_schema, actual_relation, _, reflected = self._reflect_columns(schema, relation)
        return (self._sql_name(actual_schema), self._sql_name(actual_relation.name),
                {row['name']: (self._sql_name(row['name']), _column_kind(row['type'], self.dialect)) for row in reflected})

    def columns(self, schema, relation, *, include_labels=False):
        actual_schema, actual_relation, reflected_schema, reflected = self._reflect_columns(schema, relation)
        if not include_labels:
            return [Column(row['name'], _column_kind(row['type'], self.dialect)) for row in reflected]
        return {
            'sql_schema': self._sql_name(actual_schema),
            'sql_relation': self._sql_name(actual_relation.name),
            'relation_label': _display_comment(self._relation_comment(reflected_schema, actual_relation)),
            'columns': [{'name': row['name'], 'sql_name': self._sql_name(row['name']), 'kind': _column_kind(row['type'], self.dialect),
                         'label': _display_comment(row.get('comment'))} for row in reflected],
            'foreign_keys': self._foreign_keys(reflected_schema, actual_relation, {row['name'] for row in reflected}),
        }


@contextmanager
def open_catalog(source):
    timeout = 8
    engine = source_engine(source, timeout)
    try:
        with engine.connect() as conn:
            dialect = engine.dialect.name
            if dialect not in _SUPPORTED_DIALECTS:
                raise BuilderError("کوئری‌ساز از این نوع دیتابیس پشتیبانی نمی‌کند.")
            if dialect in {"postgresql", "oracle"}:
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            if dialect == "postgresql":
                conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout * 1000}")
            yield Catalog(inspect(conn), dialect)
    finally:
        engine.dispose()
