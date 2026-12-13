from types import SimpleNamespace

import pytest

from app.services import dashboard_canvas_assistant as assistant


@pytest.fixture
def propose(monkeypatch):
    monkeypatch.setattr(assistant, 'local_model', lambda *_: pytest.fail('unexpected model request'))
    catalog = SimpleNamespace(
        schema=lambda name: name,
        relations=lambda schema: [SimpleNamespace(name='orders')],
        columns=lambda *args, **kwargs: {
            'relation_label': 'سفارش‌های ثبت‌شده',
            'columns': [
                {'name': 'id', 'label': 'شناسه یکتای سفارش', 'kind': 'number'},
                {'name': 'price', 'label': 'قیمت فروش', 'kind': 'number'},
                {'name': 'city', 'label': 'شهر مقصد', 'kind': 'text'},
            ],
            'foreign_keys': [],
        },
    )

    def run(text):
        request = assistant.AssistantRequest(question=text, schema_name='public')
        return assistant.propose(request, *assistant.build_scope(request, catalog))

    return run


def test_corrects_without_hiding_changes(propose):
    answer = propose('از جدل سفارشها ستون قیممت فروش را نماییش بده')
    assert answer['plan'].fields[0].name == 'price'
    assert 'قیممت' in answer['summary'][0]


@pytest.mark.parametrize('question, column, aggregate', [
    ('تعداد کل سفارشات', 'id', 'COUNT_ALL'),
    ('تعداد رکوردهای جدول سفارش‌ها', 'id', 'COUNT_ALL'),
    ('میانگن قیمت فروش', 'price', 'AVG'),
    ('مجموع قیمت', 'price', 'SUM'),
    ('حداکثر قیمت فروش', 'price', 'MAX'),
])
def test_offline_functions(propose, question, column, aggregate):
    field = propose(question)['plan'].fields[0]
    assert (field.name, field.aggregate) == (column, aggregate)


def test_group_and_sort(propose):
    plan = propose('تعداد سفارش ها به تفکیک شهر')['plan']
    assert plan.groups[0].name == 'city'
    assert plan.fields[-1].aggregate == 'COUNT_ALL'
    plan = propose('همه ستون‌های جدول سفارش‌ها را به ترتیب نزولی قیمت فروش نشان بده')['plan']
    assert len(plan.fields) == 3
    assert plan.order_by[0].direction == 'DESC'


def test_unsupported_filter_and_missing_column(propose):
    assert propose('مجموع قیمت فروش بیشتر از ۲۰')['status'] == 'unsupported'
    assert propose('از جدول سفارشها ستون کدپستی را نمایش بده')['status'] == 'clarify'
