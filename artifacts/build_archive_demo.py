"""Generate unmistakably fictional archive fixtures; never overwrite existing files."""
import sys
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
sys.path.append(str(Path(__file__).resolve().parents[1] / '.venv/Lib/site-packages'))
import pymupdf as fitz

skill = Path('C:/Users/admin/.gapcode/plugins/cache/gapgpt/pdf/26.722.10000/skills/pdf')
sys.path.insert(0, str(skill / 'scripts'))
from fa_pdf import register_persian_fonts, rtl_line
register_persian_fonts()
root = Path(__file__).resolve().parents[1] / 'archive_demo'
names = ['علی نمونه', 'مریم آزمایشی', 'رضا نمونه', 'سارا آزمایشی', 'امیر نمونه', 'نگار آزمایشی']
categories = [('اطلاعات تحصیلات', 'مدرک تحصیلی'), ('اطلاعات شناسنامه', 'صفحه شناسنامه'), ('کارت ملی', 'تصویر کارت ملی')]
for index in range(1, 1001):
    identifier = f'{index:010d}'
    name = names[(index - 1) % len(names)]
    for category, title in categories:
        folder = root / f'{identifier}_{name}' / category
        folder.mkdir(parents=True, exist_ok=True)
        pdf = folder / f'{title} - آزمایشی.pdf'
        if not pdf.exists():
            c = canvas.Canvas(str(pdf), pagesize=(595,842))
            c.setFillColor(HexColor('#263456')); c.rect(0,690,595,152,fill=1,stroke=0)
            c.setFillColor(HexColor('#ffffff')); c.setFont('Vazirmatn',22)
            c.drawRightString(545,775,rtl_line('سند نمونهٔ بایگانی'))
            c.setFont('Vazirmatn',14); c.drawRightString(545,735,rtl_line(title))
            c.setFillColor(HexColor('#263456')); c.setFont('Vazirmatn',17)
            for y,line in [(620,f'نام آزمایشی: {name}'),(565,f'شناسهٔ ساختگی: {identifier}'),(510,f'دسته‌بندی: {category}'),(420,'این فایل صرفاً برای آزمایش نرم‌افزار ساخته شده است.'),(375,'فاقد اعتبار هویتی، اداری یا تحصیلی')]:
                c.drawRightString(545,y,rtl_line(line))
            c.setFillColor(HexColor('#b45309')); c.setFont('Vazirmatn',30)
            c.drawCentredString(297,240,rtl_line('آزمایشی — غیرواقعی'))
            c.save()
        jpg = folder / f'{title} - آزمایشی.jpg'
        with fitz.open(pdf) as doc:
            assert doc.page_count == 1
            if not jpg.exists():
                doc[0].get_pixmap(matrix=fitz.Matrix(1,1),alpha=False).save(str(jpg))
print('Demo archive ready: 1000 personnel.')
