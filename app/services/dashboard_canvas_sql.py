"""Compile a restricted canvas plan from catalog-validated identifiers and fixed SQL tokens."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.dashboard_query_builder import BuilderError

Key = Annotated[int, Field(ge=1, le=1_000_000_000)]
Name = Annotated[str, Field(min_length=1, max_length=256)]
NUMBER = r'-?[0-9]{1,18}(?:\.[0-9]{1,10})?'
Aggregate = Literal['', 'COUNT', 'COUNT_ALL', 'COUNT_DISTINCT', 'SUM', 'AVG', 'MIN', 'MAX']


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Node(Model):
    key: Key
    schema_name: Name
    relation: Name


class ColumnRef(Model):
    key: Key
    name: Name

    def identity(self):
        return (self.key, self.name)


class Link(Model):
    a: ColumnRef
    b: ColumnRef
    keepA: bool = False
    keepB: bool = False


class Condition(Model):
    op: Literal['=', '<>', '>', '>=', '<', '<=']
    value: Annotated[str, Field(max_length=30)]


class Expression(ColumnRef):
    aggregate: Aggregate = ''

    def expression_id(self):
        return (self.key, self.name, self.aggregate)


class Projection(Expression):
    sort: Literal['', 'ASC', 'DESC'] = ''
    having: Condition | None = None


class SortTerm(Expression):
    direction: Literal['ASC', 'DESC']


class CanvasPlan(Model):
    nodes: list[Node] = Field(min_length=1, max_length=32)
    links: list[Link] = Field(default_factory=list, max_length=256)
    fields: list[Projection] = Field(default_factory=list, max_length=256)
    groups: list[ColumnRef] = Field(default_factory=list, max_length=256)
    distinct: bool = False
    order_by: list[SortTerm] | None = Field(default=None, max_length=256)


def expression_sql(column, aggregate):
    if aggregate == 'COUNT_ALL':
        return 'COUNT(*)'
    if aggregate == 'COUNT_DISTINCT':
        return f'COUNT(DISTINCT {column})'
    return f'{aggregate}({column})' if aggregate else column


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def compile_canvas(plan, catalog, *, limit=None):
    tables, columns, reflected = {}, {}, {}
    for node in plan.nodes:
        if node.key in tables:
            raise BuilderError('شناسهٔ کارت تکراری است.')
        relation = (node.schema_name, node.relation)
        if relation not in reflected:
            reflected[relation] = catalog.query_relation(*relation)
        schema, name, available = reflected[relation]
        tables[node.key] = f'{quote(schema)}.{quote(name)} t{node.key}'
        columns[node.key] = available

    def resolve(ref):
        col = columns.get(ref.key, {}).get(ref.name)
        if col is None:
            raise BuilderError('ستون انتخاب‌شده در این کارت موجود نیست.')
        name, kind = col
        return f't{ref.key}.{quote(name)}', kind

    group_ids, groups = set(), []
    for group in plan.groups:
        sql, kind = resolve(group)
        if kind == 'other' or group.identity() in group_ids:
            raise BuilderError('ستون گروه‌بندی نامعتبر یا تکراری است.')
        group_ids.add(group.identity())
        groups.append(sql)

    grouped = bool(groups) or any(field.aggregate for field in plan.fields)
    if grouped and not plan.fields:
        raise BuilderError('برای GROUP BY حداقل یک ستون خروجی انتخاب کنید.')
    selected = {field.expression_id() for field in plan.fields}
    if len(selected) != len(plan.fields):
        raise BuilderError('عبارت خروجی تکراری است.')
    emitted, fields, conditions, ordered = set(), [], [], []
    legacy_order = []
    for field in plan.fields:
        column, kind = resolve(field)
        agg = field.aggregate
        if (agg in {'SUM', 'AVG'} and kind != 'number') or (agg and agg != 'COUNT_ALL' and kind == 'other'):
            raise BuilderError('تابع تجمعی با نوع ستون سازگار نیست.')
        if grouped and not agg and field.identity() not in group_ids:
            raise BuilderError('در کوئری گروهی، هر ستون خروجی باید گروه‌بندی شود یا تابع تجمعی داشته باشد.')
        expr = expression_sql(column, agg)
        raw_id = (*field.identity(), '')
        if agg and field.identity() in group_ids and raw_id not in selected and raw_id not in emitted:
            fields.append(column)
            emitted.add(raw_id)
        fields.append(expr)
        emitted.add(field.expression_id())
        if field.having:
            if not agg or (agg not in {'COUNT', 'COUNT_ALL', 'COUNT_DISTINCT'} and kind != 'number'):
                raise BuilderError('شرط HAVING فقط برای خروجی تجمعی عددی مجاز است.')
            if not re.fullmatch(NUMBER, field.having.value):
                raise BuilderError('مقدار HAVING باید یک عدد معتبر باشد.')
            conditions.append(f'{expr} {field.having.op} {field.having.value}')
        if plan.order_by is None and field.sort:
            legacy_order.append(SortTerm(key=field.key, name=field.name, aggregate=agg, direction=field.sort))

    sort_terms = legacy_order if plan.order_by is None else plan.order_by
    sorted_ids = set()
    for term in sort_terms:
        column, kind = resolve(term)
        sort_id = term.expression_id()
        if (kind == 'other' and term.aggregate != 'COUNT_ALL') or sort_id in sorted_ids:
            raise BuilderError('عبارت مرتب‌سازی نامعتبر یا تکراری است.')
        if ((plan.distinct and fields) or term.aggregate) and sort_id not in emitted:
            raise BuilderError('عبارت مرتب‌سازی باید در خروجی انتخاب شده باشد.')
        if grouped and not term.aggregate and term.identity() not in group_ids:
            raise BuilderError('مرتب‌سازی کوئری گروهی فقط با ستون گروه‌بندی یا نتیجهٔ تابع ممکن است.')
        sorted_ids.add(sort_id)
        ordered.append(f'{expression_sql(column, term.aggregate)} {term.direction}')

    link_columns = []
    for link in plan.links:
        a, kind_a = resolve(link.a)
        b, kind_b = resolve(link.b)
        if link.a.key == link.b.key or kind_a == 'other' or kind_a != kind_b:
            raise BuilderError('اتصال باید بین دو کارت و ستون‌های سازگار باشد.')
        link_columns.append((link, f'{a} = {b}'))
    top = f'TOP ({limit}) ' if limit and catalog.dialect == 'mssql' else ''
    first = next(iter(tables))
    distinct = 'DISTINCT ' if plan.distinct else ''
    lines = ['SELECT ' + distinct + top + (', '.join(fields) if fields else '*'), 'FROM ' + tables[first]]
    included = {first}
    while len(included) < len(tables):
        crossing = [(link, sql) for link, sql in link_columns if (link.a.key in included) != (link.b.key in included)]
        if not crossing:
            key = next(key for key in tables if key not in included)
            lines.append('CROSS JOIN ' + tables[key])
        else:
            link = crossing[0][0]
            key = link.b.key if link.a.key in included else link.a.key
            types, criteria = set(), []
            for link, sql in crossing:
                if key not in (link.a.key, link.b.key):
                    continue
                l, r = (link.keepB, link.keepA) if link.a.key == key else (link.keepA, link.keepB)
                types.add({(False, False): 'INNER', (True, False): 'LEFT OUTER', (False, True): 'RIGHT OUTER', (True, True): 'FULL OUTER'}[l, r])
                criteria.append(sql)
            if len(types) != 1:
                raise BuilderError('نوع اتصال شرط‌های هم‌زمان این جدول سازگار نیست؛ نوع اتصال‌ها را یکسان کنید.')
            lines.extend([types.pop() + ' JOIN ' + tables[key], '  ON ' + '\n AND '.join(criteria)])
        included.add(key)
    if groups:
        lines.append('GROUP BY ' + ', '.join(groups))
    if conditions:
        lines.append('HAVING ' + '\n   AND '.join(conditions))
    if ordered:
        lines.append('ORDER BY ' + ', '.join(ordered))
    if limit and catalog.dialect != 'mssql':
        lines.append(f'FETCH FIRST {limit} ROWS ONLY' if catalog.dialect == 'oracle' else f'LIMIT {limit}')
    return '\n'.join(lines)
