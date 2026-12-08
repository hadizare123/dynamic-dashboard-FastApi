from pathlib import Path
from random import Random
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.table import Table, TableStyleInfo

out = Path(__file__).parent / 'sample_farsi_5000.xlsx'
wb = Workbook()
ws = wb.active
ws.title = 'داده‌های نمونه'
ws.sheet_view.rightToLeft = True
ws.sheet_view.showGridLines = False
ws.append(['شناسه', 'نام مشتری', 'شهر', 'کالا', 'مبلغ (تومان)'])
names = ['علی رضایی', 'مریم احمدی', 'حسین محمدی', 'زهرا کریمی', 'رضا موسوی', 'سارا حسینی', 'نگار مرادی', 'امیر کاظمی']
cities = ['تهران', 'اصفهان', 'شیراز', 'تبریز', 'مشهد', 'رشت', 'یزد', 'کرمان']
products = ['لپ‌تاپ', 'تلفن همراه', 'هدفون', 'صفحه‌کلید', 'ماوس', 'نمایشگر', 'چاپگر', 'تبلت']
rng = Random(42)
for i in range(1, 5001):
    ws.append([i, rng.choice(names), rng.choice(cities), rng.choice(products), rng.randrange(100, 80001) * 1000])
for row in ws:
    for cell in row:
        cell.font = Font(name='Tahoma', size=11)
        cell.alignment = Alignment(horizontal='right', vertical='center')
for cell in ws[1]:
    cell.font = Font(name='Tahoma', size=11, bold=True, color='FFFFFF')
    cell.fill = PatternFill('solid', fgColor='17365D')
ws.row_dimensions[1].height = 30
ws.sheet_format.defaultRowHeight = 22
for col, width in {'A':12, 'B':26, 'C':20, 'D':24, 'E':25}.items():
    ws.column_dimensions[col].width = width
for row in ws.iter_rows(min_row=2):
    row[0].number_format = '0'
    row[4].number_format = '#,##0'
table = Table(displayName='SampleData', ref='A1:E5001')
table.tableStyleInfo = TableStyleInfo(name='TableStyleMedium2', showRowStripes=True)
ws.add_table(table)
ws.freeze_panes = 'A2'
wb.save(out)
check = load_workbook(out)
assert check.active.max_row == 5001 and check.active.max_column == 5
assert check.active['A5001'].value == 5000
print(out)
