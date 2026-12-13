"""Validated query canvas proposals from the selected database schema and a loopback model."""

import http.client
import json
import os
import re
import unicodedata
from threading import BoundedSemaphore
from typing import Literal

from pydantic import Field, ValidationError

from app.services.dashboard_canvas_sql import Aggregate, CanvasPlan, Model, compile_canvas
from app.services.dashboard_query_builder import BuilderError
from app.services.dashboard_canvas_language import interpret


class AssistantUnavailable(RuntimeError):
    pass


class AssistantRequest(Model):
    selected_table: str | None = Field(default=None, max_length=256)
    question: str = Field(min_length=1, max_length=600)
    schema_name: str = Field(min_length=1, max_length=256)
    current: CanvasPlan | None = None


class Pick(Model):
    column: str
    aggregate: Aggregate


class Sort(Pick):
    direction: Literal['ASC', 'DESC']


class Join(Model):
    edge: str
    kind: Literal['INNER', 'LEFT', 'RIGHT', 'FULL']


class Proposal(Model):
    status: Literal['plan', 'clarify', 'unsupported']
    message: str = Field(max_length=350)
    tables: list[str] = Field(max_length=12)
    joins: list[Join] = Field(max_length=32)
    fields: list[Pick] = Field(max_length=64)
    groups: list[str] = Field(max_length=32)
    order: list[Sort] = Field(max_length=32)
    distinct: bool


_SQL_TEXT = re.compile(r'(?is)```|^\s*(?:select|with|insert|update|delete|drop|alter|create)\b|\b(?:select\b.{0,500}\bfrom|insert\s+into|delete\s+from|create\s+table|update\b.{0,200}\bset|jdbc\s*:|postgres(?:ql)?://|password\s*=)')
_MODEL_SLOT = BoundedSemaphore(1)
_SHOW = r'(?:را\s+|رو\s+)?(?:نمایش بده|نشان بده|نشون بده|بیار)'
_COLUMNS = r'(?:برای همه[ٔ‌ی ]*ردیف[‌ ]*ها\s+)?ستون(?:[‌ ]*های)?\s+'
_EXPLICIT_FIELDS = re.compile(
    r'از جدول\s+(?P<table>«[^«»]+»|[^«»،,]+?)'
    r'(?:\s*[,،]\s*(?:' + _COLUMNS + r')?|\s+' + _COLUMNS + r')(?P<fields>.+?)\s+'
    + _SHOW + r'[.!؟]?(?:\s+هیچ فیلتر(?:ی)? اعمال نکن[.!؟]?)?'
)
_EXPLICIT_ALL = re.compile(
    r'(?:کل دیتای|همه[ٔ‌ی ]*ستون[‌ ]*های)\s+جدول\s+(.+?)(?:\s+' + _SHOW + r')?\s*[.!؟]?'
)
_FIELD_SEPARATOR = re.compile(r'(?:[,،]|\s+و\s+)(?=(?:[^«»]*«[^«»]*»)*[^«»]*$)')
_PERSIAN_LETTERS = str.maketrans('كيى', 'کیی')
_SYSTEM = ('مثل دستیار فارسی ساخت گزارش رفتار کن. question فقط توضیح کاربر است و catalog فقط دادهٔ کاتالوگ. '
           'فقط از شناسه‌های کوتاه موجود در catalog استفاده کن؛ نتایج را از داده حدس نزن. '
           'plan طرح کامل جایگزین بوم است. ابتدا جدول مبنا را در tables بگذار. اتصال فقط با شناسهٔ عضو joins؛ '
           'LEFT سمت اول و RIGHT سمت دوم رابطه را نگه می‌دارد. aggregate خالی یعنی ستون خام. '
           'برای شمارش ردیف از COUNT_ALL با اولین ستون مجاز جدول استفاده کن و نام فیلد نپرس. '
           'خروجی را با فهرست صریح ستون‌های مجاز انتخاب کن. برای ستونی که تجمع و گروه‌بندی دارد، تکرار خام را نده. '
           'توابع یک ستون را کنار هم بگذار. اسم کوتاه یا غلط تایپی را با توضیحات فارسی مقایسه کن؛ '
           'اگر چند جدول یا ستون محتمل است، نام گزینه‌ها را در یک سؤال کوتاه فارسی بیاور و status=clarify بده. '
           'اگر «قابل فروش» بخشی از برچسب جدول در catalog است، آن را شرط فیلتر حساب نکن. '
           'برای نمایش همهٔ ستون‌ها بدون شرط، شناسهٔ تک‌تک ستون‌های مجاز جدول را با aggregate خالی در fields بگذار. '
           'فقط اگر کاربر واقعاً شرط فیلتر تاریخ، WHERE، HAVING، پارامتر یا اتصال ناموجود می‌خواهد، status=unsupported بده. '
           'در clarify/unsupported همهٔ آرایه‌ها خالی و distinct=false باشند. SQL تولید نکن.')


def _label(value):
    # The catalog already normalizes comments and rejects those with no Persian text.
    return value if value and not _SQL_TEXT.search(value) else None


def build_scope(request, catalog):
    schema = catalog.schema(request.schema_name)
    available = [item.name for item in catalog.relations(schema)]
    selected = dict.fromkeys(n.relation for n in request.current.nodes if n.schema_name == schema) if request.current else {}
    if any(name not in available for name in selected):
        raise BuilderError('ساختار جدول‌های بوم تغییر کرده است؛ بوم را بازخوانی کنید.')
    if len(available) > 12:
        if not 1 <= len(selected) <= 12:
            raise BuilderError('این اسکیما بیش از ۱۲ جدول یا ویو دارد؛ ابتدا ۱ تا ۱۲ مورد مرتبط از همین اسکیما را به بوم اضافه کنید.')
        candidates = selected
    else:
        candidates = available

    tables, names, columns, joins = {}, {}, {}, {}
    public = {'tables': [], 'joins': []}
    for relation in candidates:
        name = (schema, relation)
        meta = catalog.columns(*name, include_labels=True)
        label = _label(meta['relation_label'])
        described = [(col, _label(col['label'])) for col in meta['columns']]
        described = [(col, text) for col, text in described if text]
        if not label or not described:
            continue
        if len(described) > 40:
            raise BuilderError('یک جدول در دامنهٔ دستیار بیش از ۴۰ ستون دارای توضیح فارسی دارد.')
        tid = f't{len(tables) + 1}'
        tables[tid] = (name, label, meta['foreign_keys'])
        names[name] = tid
        shown = []
        for j, (col, text) in enumerate(described, 1):
            cid = f'{tid}c{j}'
            columns[cid] = (tid, col['name'], text, col['kind'])
            shown.append({'id': cid, 'label': text, 'kind': col['kind']})
        public['tables'].append({'id': tid, 'label': label, 'columns': shown})
    if not tables:
        raise BuilderError('در دامنهٔ دستیار، جدول یا ویویی با توضیح فارسی برای خودش و دست‌کم یکی از ستون‌هایش پیدا نشد.')
    ref = {(t, c): cid for cid, (t, c, _, _) in columns.items()}
    for tid, (_, _, foreign_keys) in tables.items():
        for fk in foreign_keys:
            peer = names.get((fk['schema'], fk['relation']))
            if not peer or peer == tid or len(fk['columns']) != len(fk['referred_columns']):
                continue
            pairs = [(ref.get((tid, a)), ref.get((peer, b))) for a, b in zip(fk['columns'], fk['referred_columns'])]
            if not pairs or not all(a and b and columns[a][3] == columns[b][3] != 'other' for a, b in pairs):
                continue
            if pairs in joins.values():
                continue
            if len(joins) == 64:
                raise BuilderError('تعداد رابطه‌های کاتالوگ دستیار بیش از حد است؛ دامنه را کوچک‌تر کنید.')
            jid = f'j{len(joins) + 1}'
            joins[jid] = pairs
            public['joins'].append({'id': jid, 'pairs': pairs})
    return tables, columns, joins, public


def project_current(plan, tables, columns, joins):
    if not plan:
        return None
    lookup = {item[0]: tid for tid, item in tables.items()}
    nodes = {n.key: lookup.get((n.schema_name, n.relation)) for n in plan.nodes}
    if None in nodes.values() or len(nodes) != len(plan.nodes) or len(set(nodes.values())) != len(nodes):
        return None
    ref = {(t, c): cid for cid, (t, c, _, _) in columns.items()}

    def cid(col):
        return ref[(nodes[col.key], col.name)]

    def link_type(left, right):
        return {(False, False): 'INNER', (True, False): 'LEFT', (False, True): 'RIGHT', (True, True): 'FULL'}[left, right]

    try:
        edges = {}
        for link in plan.links:
            a, b = cid(link.a), cid(link.b)
            edges[(a, b)] = link_type(link.keepA, link.keepB)
            edges[(b, a)] = link_type(link.keepB, link.keepA)
        return {'tables': list(nodes.values()), 'distinct': plan.distinct,
                'fields': [{'column': cid(f), 'aggregate': f.aggregate, 'has_condition': f.having is not None} for f in plan.fields],
                'groups': [cid(f) for f in plan.groups],
                'order': [{'column': cid(f), 'aggregate': f.aggregate, 'direction': f.direction} for f in plan.order_by or []],
                'joins': [{'edge': jid, 'kind': edges[pairs[0]]} for jid, pairs in joins.items()
                          if pairs[0] in edges and all(edges.get(pair) == edges[pairs[0]] for pair in pairs)]}
    except KeyError:
        return None


def local_model(payload):
    if not _MODEL_SLOT.acquire(blocking=False):
        raise AssistantUnavailable('دستیار در حال پاسخ‌گویی است؛ کمی بعد دوباره تلاش کنید.')
    conn = None
    try:
        port = int(os.getenv('DASHBOARD_CANVAS_ASSISTANT_PORT', '8081'))
        if not 1 <= port <= 65535:
            raise ValueError
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=45)
        request = {'messages': [{'role': 'system', 'content': _SYSTEM},
                               {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
                   'response_format': {'type': 'json_schema', 'json_schema': {'name': 'canvas_proposal', 'strict': True, 'schema': Proposal.model_json_schema()}},
                   'stream': False, 'temperature': 0, 'max_tokens': 1800}
        conn.request('POST', '/v1/chat/completions', json.dumps(request).encode(), {'Content-Type': 'application/json'})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError
            raw = response.read(65_537)
            if len(raw) > 65_536:
                raise ValueError
        choice = json.loads(raw)['choices'][0]
        if choice['finish_reason'] != 'stop':
            raise ValueError
        return Proposal.model_validate_json(choice['message']['content'])
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, IndexError):
        raise AssistantUnavailable('مدل محلی در دسترس نیست یا پاسخ ساختاریافتهٔ معتبر نداد.') from None
    finally:
        if conn is not None:
            conn.close()
        _MODEL_SLOT.release()


def _label_words(label):
    text = unicodedata.normalize('NFKC', label).translate(_PERSIAN_LETTERS).casefold()
    text = ''.join(c for c in text if not unicodedata.category(c).startswith('M') and c != 'ـ')
    text = re.sub(r'[\s\u200c]+(های|ها)\b', r'\1', text)
    return re.findall(r'[^\W_]+', text)


def _word_forms(word):
    for suffix in ('های', 'ها'):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return (word, word[:-len(suffix)])
    return (word,)


def _edit_distance(left, right):
    # Insertion, deletion, substitution, and adjacent transposition.
    previous = list(range(len(right) + 1))
    older = None
    for i, a in enumerate(left, 1):
        row = [i]
        for j, b in enumerate(right, 1):
            cost = min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (a != b))
            if i > 1 and j > 1 and a == right[j - 2] and left[i - 2] == b:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        older, previous = previous, row
    return previous[-1]


def _partial_match(words, label, budget):
    # Every supplied word must match in order; only catalog words may be omitted.
    costs = [0] + [budget + 1] * len(words)
    for target in label:
        for i in range(len(words), 0, -1):
            remaining = budget - costs[i - 1]
            if remaining < 0:
                continue
            for a in _word_forms(words[i - 1]):
                for b in _word_forms(target):
                    if a == b:
                        costs[i] = min(costs[i], costs[i - 1])
                    elif remaining and min(len(a), len(b)) >= 3 and max(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= remaining:
                        cost = _edit_distance(a, b)
                        if cost <= remaining:
                            costs[i] = min(costs[i], costs[i - 1] + cost)
    return costs[-1] <= budget


def _label_matches(text, options):
    words = _label_words(text)
    compact = ''.join(words)
    if not compact or any(len(word) > 80 for word in words):
        return []
    candidates = [(option, _label_words(option['label'])) for option in options]
    exact = [option for option, label in candidates if ''.join(label) == compact]
    if exact:
        return exact
    ordered = [option for option, label in candidates if _partial_match(words, label, 0)]
    if ordered:
        leading = [option for option in ordered if all(
            set(_word_forms(given)) & set(_word_forms(actual))
            for given, actual in zip(words, _label_words(option['label']))
        )]
        return leading if len(leading) == 1 and len(compact) >= 4 else ordered
    budget = 2 if len(compact) >= 10 else 1
    return [option for option, label in candidates if _partial_match(words, label, budget)]


_COMMAND_WORDS = set(
    'ستون ستونها ستونهای جدول جدولها نمایش بده نشان نشون بیار همه کل دیتای داده ردیف ردیفها ردیفهای رکورد رکوردها رکوردهای سطر سطرها سطرهای اصلی تعداد شمارش بشمار '
    'جمع مجموع میانگین متوسط حداقل حداکثر کمترین بیشترین کمینه بیشینه تفکیک گروه مرتبط گروهی بندی '
    'مرتب ترتیب صعودی نزولی معیار بوم فعلی خروجی اتصال داخلی چپ راست کامل دوطرفه '
    'تکراری غیرتکراری یکتا متفاوت فیلتر فیلتری شرط بدون پارامتر'.split()
)


def _correct_question(text, public):
    labels = [item['label'] for table in public['tables'] for item in (table, *table['columns'])]
    vocabulary = _COMMAND_WORDS | {word for label in labels for word in _label_words(label)}
    text = unicodedata.normalize('NFKC', text).translate(_PERSIAN_LETTERS)
    text = ''.join(char for char in text if not unicodedata.category(char).startswith('M') and char != 'ـ')
    text = re.sub(r'[\s‌]+(های|ها)\b', r'\1', text)
    corrections = {}
    table_starts = {words[0] for table in public['tables'] if (words := _label_words(table['label']))}

    def replace(match):
        word = match.group()
        if word in vocabulary or len(word) > 48 or not word.isalpha():
            return word
        if any(form in vocabulary for form in _word_forms(word)[1:]):
            return word
        choices = vocabulary
        if re.search(r'جدول\s+«?$', text[:match.start()]):
            choices = table_starts
        elif len(word) < 4:
            if word not in {'جدل', 'جول', 'ستو'}:
                return word
            choices = {'جدول', 'ستون'}
        candidates = [candidate for candidate in choices if len(candidate) >= 4
                      and abs(len(candidate) - len(word)) <= 1 and _edit_distance(word, candidate) == 1]
        if len(candidates) != 1:
            return word
        corrections[word] = candidates[0]
        return candidates[0]

    return re.sub(r'[آ-ی]+', replace, text), corrections


def _name_problem(kind, text, matches):
    if not matches:
        return f'برای {kind} «{text[:60]}» در دامنهٔ فعلی تطبیق مطمئنی پیدا نکردم. بخش دیگری از نامش را بنویسید.'
    labels = '، '.join(f'«{option["label"][:60]}»' for option in matches[:3])
    extra = ' و گزینه‌های دیگر' if len(matches) > 3 else ''
    return f'منظورتان از {kind} «{text[:60]}» کدام است؟ {labels}{extra}. لطفاً نام دقیق‌تر را بنویسید.'


def _explicit_projection(question, public):
    # Match whole request patterns; never drop an extra filter or sort clause.
    fields = _EXPLICIT_FIELDS.fullmatch(question)
    whole = _EXPLICIT_ALL.fullmatch(question) if not fields else None
    if not fields and not whole:
        return None
    label = (fields['table'] if fields else whole[1]).strip().strip('«»')
    matches = _label_matches(label, public['tables'])
    if len(matches) != 1:
        return _name_problem('جدول', label, matches)
    table = matches[0]
    selected = []
    if fields:
        for text in _FIELD_SEPARATOR.split(fields['fields']):
            name = text.strip().strip('«»')
            matches = _label_matches(name, table['columns'])
            if len(matches) != 1:
                return _name_problem('ستون', name, matches)
            cid = matches[0]['id']
            if cid in selected:
                return f'ستون «{matches[0]["label"][:60]}» بیش از یک بار انتخاب شده است. لطفاً نام ستون‌ها را جداگانه بنویسید.'
            selected.append(cid)
    else:
        selected = [column['id'] for column in table['columns']]
    return Proposal(status='plan', message='', tables=[table['id']], joins=[],
                    fields=[Pick(column=cid, aggregate='') for cid in selected], groups=[], order=[], distinct=False)


def _ordered_projection(question, public):
    parts = re.split(r'\s+به ترتیب\s+', question, maxsplit=1)
    if len(parts) != 2:
        return None
    head, tail = parts
    base = _explicit_projection(re.sub(r'\s+(را|رو)$', '', head) + ' نمایش بده', public)
    if not isinstance(base, Proposal):
        return None
    table = next(item for item in public['tables'] if item['id'] == base.tables[0])
    column_name = re.sub(r'\s+' + _SHOW + r'[.!؟]?$', '', tail)
    direction = 'DESC' if 'نزولی' in column_name else 'ASC'
    column_name = re.sub(r'\b(صعودی|نزولی)\b', '', column_name).strip()
    matches = _label_matches(column_name, table['columns'])
    if len(matches) != 1:
        return _name_problem('ستون', column_name, matches)
    base.order = [Sort(column=matches[0]['id'], aggregate='', direction=direction)]
    return base


def propose(request, tables, columns, joins, public):
    question = request.question.strip()
    if not question or _SQL_TEXT.search(question):
        raise BuilderError('درخواست را به‌صورت توضیح فارسی و بدون متن SQL یا اطلاعات اتصال بنویسید.')
    question, corrections = _correct_question(question, public)
    current = project_current(request.current, tables, columns, joins)
    answer = _ordered_projection(question, public) or _explicit_projection(question, public)
    if not isinstance(answer, Proposal):
        selected = next((tid for tid, (name, _, _) in tables.items() if name[1] == request.selected_table), None)
        parsed = interpret(question, public, current, selected)
        if isinstance(parsed, dict) and 'choices' in parsed:
            return {'status': 'clarify', 'message': 'چند جدول مشابه پیدا شد. یکی را انتخاب کنید:',
                    'choices': [{'name': tables[tid][0][1], 'label': tables[tid][1]} for tid in parsed['choices']]}
        if parsed is not None:
            answer = Proposal.model_validate(parsed) if isinstance(parsed, dict) else parsed
    if isinstance(answer, str):
        return {'status': 'clarify', 'message': answer}
    if answer is None:
        answer = local_model({'question': question, 'catalog': public, 'current': current})
    if answer.status == 'unsupported':
        return {'status': 'unsupported', 'message': 'دستیار نتوانست برای این درخواست طرحی بسازد. نام فارسی جدول و ستون‌ها را مشخص کنید. اگر گزارش به شرط فیلتر نیاز دارد، آن را دستی تنظیم کنید.'}
    if answer.status == 'clarify':
        return {'status': 'clarify', 'message': answer.message.strip() or 'لطفاً جزئیات بیشتری دربارهٔ گزارش بنویسید.'}
    if not answer.fields:
        raise BuilderError('طرح باید ستون‌های خروجی را صریحاً از کاتالوگ مجاز انتخاب کند.')
    seen_columns = set()
    previous = None
    for field in answer.fields:
        if field.column != previous and field.column in seen_columns:
            raise BuilderError('همهٔ توابع یک ستون باید پشت سر هم باشند.')
        seen_columns.add(field.column)
        previous = field.column
    if {f.column for f in answer.fields if not f.aggregate} & {f.column for f in answer.fields if f.aggregate}:
        raise BuilderError('ستون خام و تابع همان ستون را جداگانه انتخاب نکنید.')
    keys = {tid: i for i, tid in enumerate(answer.tables, 1)}
    if len(keys) != len(answer.tables) or len(set(j.edge for j in answer.joins)) != len(answer.joins):
        raise BuilderError('طرح پیشنهادی کارت یا اتصال تکراری دارد.')

    def ref(cid):
        tid, name, _, _ = columns[cid]
        return {'key': keys[tid], 'name': name}

    def label(cid):
        tid, _, text, _ = columns[cid]
        return f'{tables[tid][1]} / {text}'

    try:
        nodes = [{'key': key, 'schema_name': tables[tid][0][0], 'relation': tables[tid][0][1]} for tid, key in keys.items()]
        links = []
        adjacency = {tid: set() for tid in keys}
        endpoints = set()
        for join in answer.joins:
            for a, b in joins[join.edge]:
                ta, tb = columns[a][0], columns[b][0]
                edge = frozenset((ta, tb))
                if edge in endpoints:
                    raise BuilderError('برای هر جفت جدول فقط یک رابطهٔ کلید خارجی را انتخاب کنید.')
                adjacency[ta].add(tb)
                adjacency[tb].add(ta)
                links.append({'a': ref(a), 'b': ref(b), 'keepA': join.kind in {'LEFT', 'FULL'}, 'keepB': join.kind in {'RIGHT', 'FULL'}})
            endpoints.add(edge)
        # Restrict the proposal to a join tree; existing manual canvas joins are unchanged.
        if not keys or len(endpoints) != len(keys) - 1:
            raise BuilderError('طرح دستیار باید جدول‌های متصل و بدون چرخه داشته باشد.')
        visited, todo = set(), [next(iter(keys))]
        while todo:
            node = todo.pop()
            if node not in visited:
                visited.add(node)
                todo.extend(adjacency[node] - visited)
        if visited != set(keys):
            raise BuilderError('جدول‌های طرح پیشنهادی به هم متصل نیستند.')
        plan = CanvasPlan.model_validate({'nodes': nodes, 'links': links, 'distinct': answer.distinct,
                                          'fields': [{**ref(f.column), 'aggregate': f.aggregate} for f in answer.fields],
                                          'groups': [ref(c) for c in answer.groups],
                                          'order_by': [{**ref(f.column), 'aggregate': f.aggregate, 'direction': f.direction} for f in answer.order]})
        summary = [f'جدول‌ها: {"، ".join(tables[t][1] for t in keys)}']
        if answer.joins:
            summary.append('اتصال‌ها: ' + '؛ '.join(f'{j.kind}: ' + '، '.join(f'{label(a)} ↔ {label(b)}' for a, b in joins[j.edge]) for j in answer.joins))
        summary.append('خروجی: ' + ('، '.join('COUNT(*)' if f.aggregate == 'COUNT_ALL' else f'{f.aggregate}({label(f.column)})' if f.aggregate else label(f.column) for f in answer.fields) or 'همهٔ ستون‌ها'))
        if answer.groups:
            summary.append('گروه‌بندی: ' + '، '.join(label(c) for c in answer.groups))
        if answer.order:
            summary.append('مرتب‌سازی: ' + '، '.join(f'{label(f.column)} {f.aggregate} {f.direction}' for f in answer.order))
        if answer.distinct:
            summary.append('حذف ردیف‌های تکراری')
        if corrections:
            summary.insert(0, 'اصلاح املایی: ' + '، '.join(f'«{wrong}» به «{right}»' for wrong, right in corrections.items()))
        return {'status': 'plan', 'plan': plan, 'summary': summary}
    except (KeyError, ValidationError):
        raise BuilderError('طرح پیشنهادی با دامنهٔ مجاز کاتالوگ سازگار نیست.') from None


def validate_proposal(reply, catalog):
    if reply['status'] == 'plan':
        compile_canvas(reply['plan'], catalog)  # Validate only; never execute or return SQL.
    return reply
