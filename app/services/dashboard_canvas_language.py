"""Offline report intents. Only catalog identifiers can enter a proposal."""

import re


FUNCTIONS = {
    'جمع': 'SUM', 'مجموع': 'SUM', 'میانگین': 'AVG', 'متوسط': 'AVG',
    'کمینه': 'MIN', 'حداقل': 'MIN', 'کمترین': 'MIN',
    'بیشینه': 'MAX', 'حداکثر': 'MAX', 'بیشترین': 'MAX',
}


def _pick(column, aggregate=''):
    return {'column': column, 'aggregate': aggregate}


def _plan(tables, fields, joins=(), groups=(), order=(), distinct=False):
    return dict(status='plan', message='', tables=list(tables), fields=fields, joins=list(joins),
                groups=list(groups), order=list(order), distinct=distinct)


def _identifier(table):
    candidates = [col['id'] for col in table['columns']
                  if re.search(r'شناسه یکتا|کلید اصلی|^کد\b', col['label'])]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _context_command(text, current, tables):
    count = 'ردیفهای جدول اصلی' in text
    grouped = 'به تفکیک گروه مرتبط' in text
    sort = 'بوم فعلی' in text and 'مرتب' in text
    if not (count or grouped or sort):
        return None
    if not current or not current['tables']:
        return 'ابتدا جدول مورد نظر را روی بوم قرار دهید.'
    if any(field['has_condition'] for field in current['fields']):
        return 'بوم شرط تجمیعی دارد. برای حفظ شرط، این تغییر را دستی انجام دهید.'
    if sort:
        fields = [_pick(field['column'], field['aggregate']) for field in current['fields']]
        metrics = [field for field in fields if field['aggregate']]
        if len(metrics or fields) != 1:
            return 'برای مرتب‌سازی، نام یک ستون یا معیار را مشخص کنید.'
        direction = 'ASC' if 'صعودی' in text or 'کمترین به بیشترین' in text else 'DESC'
        return _plan(current['tables'], fields, current['joins'], current['groups'],
                     [dict((metrics or fields)[0], direction=direction)], current['distinct'])
    main = current['tables'][0]
    identifier = _identifier(tables[main]) or tables[main]['columns'][0]['id']
    if count:
        return _plan([main], [_pick(identifier, 'COUNT_ALL')])
    groups = current['groups'] or [col['id'] for col in tables[main]['columns'] if col['kind'] == 'text'
                                  and col['id'] in {field['column'] for field in current['fields']}]
    if not groups:
        groups = [col['id'] for col in tables[main]['columns'] if col['kind'] == 'text']
    if len(groups) != 1 or not groups[0].startswith(main + 'c'):
        return 'ستون گروه‌بندی را روی جدول اصلی انتخاب کنید.'
    return _plan([main], [_pick(groups[0]), _pick(identifier, 'COUNT_ALL')], groups=groups)


def _mentions(text, labels):
    spans = []
    for key, label in labels.items():
        phrase = label.split('؛')[0].strip()
        pattern = r'(?<!\w)' + re.escape(phrase) + r'(?!\w)'
        spans.extend((match.start(), match.end(), key) for match in re.finditer(pattern, text))
    found = []
    for start, end, key in sorted(spans, key=lambda span: (span[0], -span[1])):
        if not found or start >= found[-1][1]:
            found.append((start, end, key))
        elif (start, end) == found[-1][:2]:
            found[-1] = (start, end, None)
    return found


def _connect(required, public, kind):
    connected = {required[0]}
    links = []
    while len(connected) < len(required):
        options = []
        for edge in public['joins']:
            left, right = (column.split('c')[0] for column in edge['pairs'][0])
            if left not in required or right not in required or (left in connected) == (right in connected):
                continue
            options.append((left, right, edge['id']))
        if not options:
            return None
        left, right, edge = options[0]
        if sum({first, second} == {left, right} for first, second, _ in options) > 1:
            return None
        direction = kind
        if left not in connected:
            direction = {'LEFT': 'RIGHT', 'RIGHT': 'LEFT'}.get(kind, kind)
        links.append({'edge': edge, 'kind': direction})
        connected.update((left, right))
    return links


def normalize(text):
    text = re.sub(r'[\s‌]+(ها|های)\b', r'\1', text)
    return ' '.join(text.replace('‌', ' ').replace('ٔ', '').replace('ي', 'ی').replace('ك', 'ک').split())


def _stem(word):
    return re.sub(r'(?<=\w{3})(?:های|ها|ات)$', '', word)


def _short_count(text, tables, selected=None):
    match = re.fullmatch(r'(?:تعداد|شمارش) (?:کل )?(?:(?:رکورد|ردیف|سطر)(?:های|ها)? )?'
                         r'(?:جدول )?(\w+(?: \w+)*?)(?: به تفکیک (\w+))?'
                         r'(?: (?:را |رو )?(?:نشان بده|نمایش بده|بگو|بیار|نشون بده))?[.؟]?', text)
    if not match:
        return None
    def words(label):
        return [re.sub(r'(?<=\w{3})ان$', '', _stem(word)) for word in normalize(label).split()]

    requested = words(match[1])
    candidates = [table for table in tables.values()
                  if words(table['label'])[:len(requested)] == requested]
    if len(candidates) > 1:
        if selected not in [table['id'] for table in candidates]:
            return {'choices': [table['id'] for table in candidates]}
        candidates = [tables[selected]]
    if len(candidates) != 1:
        return None
    table = candidates[0]
    identifier = _identifier(table) or table['columns'][0]['id']
    count = _pick(identifier, 'COUNT_ALL')
    if not match[2]:
        return _plan([table['id']], [count])
    choices = [col['id'] for col in table['columns']
               if _stem(match[2]) in map(_stem, normalize(col['label']).split())]
    if len(choices) == 1:
        count['column'] = next((col['id'] for col in table['columns'] if col['id'] != choices[0]), identifier)
        return _plan([table['id']], [_pick(choices[0]), count], groups=choices)
    return 'ستون گروه‌بندی را مشخص کنید.'


def interpret(question, public, current, selected=None):
    text = normalize(question)
    if re.search(r'پارامتر|با شرط|بدون جدول واسط|ساکن |بیشتر از|کمتر از|بعد از|قبل از|بزرگتر از|کوچکتر از|به شرط|مساوی|[<>=]|\b(?:where|having)\b', text, re.I):
        return _plan([], []) | {'status': 'unsupported'}
    tables = {table['id']: table for table in public['tables']}
    context = _context_command(text, current, tables) or _short_count(text, tables, selected)
    if context is not None:
        return context
    distinct = bool(re.search(r'غیرتکراری|بدون (?:ردیف )?تکرار|متفاوت|بدون تکرار', text))
    descending = 'نزولی' in text or 'بیشترین به کمترین' in text
    ascending = 'صعودی' in text or 'کمترین به بیشترین' in text
    direction = 'DESC' if descending else 'ASC' if ascending else ''
    group = re.search(r'به تفکیک |بر اساس (?=گروه )|گروه بندی بر اساس ', text)
    functions = list(dict.fromkeys(FUNCTIONS[word] for word in text.split() if word in FUNCTIONS))
    if direction:
        functions = [FUNCTIONS[word] for word in text.split('از بیشترین')[0].split('از کمترین')[0].split()
                     if word in FUNCTIONS]
    counting = bool(re.search(r'شمارش|بشمار|^تعداد ', text)) and not functions
    join = re.search(r'اتصال (چپ|راست|داخلی|کامل)', text)
    if not (group or functions or counting or distinct or direction or join):
        return None
    table_hits = _mentions(text, {key:normalize(table['label']) for key, table in tables.items()})
    if any(key is None for _, _, key in table_hits):
        return 'چند جدول با این نام پیدا شد؛ نام دقیق‌تر را وارد کنید.'
    required = list(dict.fromkeys(key for _, _, key in table_hits))
    columns = {col['id']: normalize(col['label']) for key, table in tables.items()
               if not required or key in required for col in table['columns']}
    if counting and distinct:
        text = text.replace('شناسههای غیرتکراری', 'شناسه').replace('شناسههای متفاوت', 'شناسه')
    hits = _mentions(text, columns)
    if functions and not any(start < (group.start() if group else len(text)) for start, _, _ in hits):
        phrase = text[:group.start()] if group else text
        phrase = re.split(r' (?:از جدول|در جدول|را |رو |نشان بده|نمایش بده)', phrase)[0]
        phrase = re.sub(r'^(?:' + '|'.join(FUNCTIONS) + r') ', '', phrase).strip()
        choices = [key for key, label in columns.items() if phrase and label.startswith(phrase + ' ')]
        if len(choices) == 1:
            hits.insert(0, (0, len(phrase), choices[0]))
    if any(key is None for _, _, key in hits):
        return 'نام ستون مشترک است. نام جدول را هم مشخص کنید.'
    selected = list(dict.fromkeys(key for _, _, key in hits))
    if counting and not selected and len(required) == 1:
        identifier = _identifier(tables[required[0]])
        if identifier and not distinct:
            selected.append(identifier)
    if not selected:
        return 'نام فارسی ستون مورد نظر را دقیق‌تر بنویسید.'
    for column in selected:
        owner = column.split('c')[0]
        if owner not in required:
            required.append(owner)
    kind = {'چپ': 'LEFT', 'راست': 'RIGHT', 'کامل': 'FULL', 'داخلی': 'INNER'}[join[1]] if join else 'INNER'
    links = _connect(required, public, kind)
    if links is None:
        return 'برای این جدول‌ها ارتباط یکتایی پیدا نشد؛ جدول‌های واسط را مشخص کنید.'
    if join and not links:
        return 'برای اتصال، هر دو جدول را مشخص کنید.'
    groups = []
    if group:
        groups = [key for start, _, key in hits if start >= group.end()][:1]
        if not groups:
            return 'نام ستون گروه‌بندی را مشخص کنید.'
    if counting:
        functions = ['COUNT_DISTINCT' if distinct else 'COUNT']
        distinct = False
    fields = [_pick(column) for column in groups]
    measures = [col for col in selected if col not in groups]
    if functions and len(measures) != 1:
        return 'برای محاسبه، یک ستون مشخص کنید.'
    for column in measures:
        fields.extend(_pick(column, function) for function in functions or [''])
    order = []
    if direction:
        target = next((field for field in fields if field['column'] == hits[-1][2]), None) if hits else None
        if not target:
            return 'نام ستون مرتب‌سازی را مشخص کنید.'
        order.append(dict(target, direction=direction))
    return _plan(required, fields, links, groups, order, distinct)
