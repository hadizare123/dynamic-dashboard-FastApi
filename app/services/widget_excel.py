import json
from datetime import date, datetime, time, timedelta
from io import BytesIO
from math import isfinite
from typing import Annotated
from zipfile import ZipFile

from openpyxl import DEFUSEDXML, load_workbook
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_FILE = 2 * 1024 * 1024
MAX_EXPANDED = 16 * 1024 * 1024
MAX_SNAPSHOT = 512 * 1024
MAX_COLUMNS = 40
XLSX_LAST_ROW = 1_048_576  # File format boundary, not an import policy.
Text = Annotated[str, Field(max_length=1000)]
Label = Annotated[str, Field(min_length=1, max_length=150)]
Cell = Text | bool | int | float | None
Row = Annotated[list[Cell], Field(max_length=MAX_COLUMNS)]


class ExcelImportError(ValueError):
    pass


class ExcelTable(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)

    sheet: Label
    headers: list[Label] = Field(min_length=1, max_length=MAX_COLUMNS)
    rows: list[Row] = Field(min_length=1)

    @model_validator(mode='after')
    def check_table(self):
        if any(not name.strip() for name in [self.sheet, *self.headers]):
            raise ValueError('نام شیت یا ستون خالی است.')
        for row in self.rows:
            if len(row) != len(self.headers):
                raise ValueError('تعداد سلول‌ها با تعداد ستون‌ها یکسان نیست.')
            for value in row:
                if type(value) is int and abs(value) > 2**53 - 1:
                    raise ValueError('عدد صحیح خارج از محدودهٔ مجاز است.')
        texts = [self.sheet, *self.headers, *(value for row in self.rows for value in row if isinstance(value, str))]
        if any('\x00' in value for value in texts):
            raise ValueError('دادهٔ جدول شامل نویسهٔ نامعتبر است.')
        serialized = json.dumps(self.model_dump(), ensure_ascii=False)
        if len(serialized.encode('utf-8')) > MAX_SNAPSHOT:
            raise ValueError('حجم دادهٔ جدول بیشتر از حد مجاز است.')
        return self

    def grid(self):
        keys = [f'c{index}' for index in range(1, len(self.headers) + 1)]
        return keys, [dict(zip(keys, row)) for row in self.rows]


def _cell(value):
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(sep=' ') if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, int):
        return value if abs(value) <= 2**53 - 1 else str(value)
    if isinstance(value, float):
        if not isfinite(value):
            return None
        if value.is_integer() and abs(value) > 2**53 - 1:
            return str(int(value))
        return value
    return str(value)


def read_excel_table(contents: bytes) -> ExcelTable:
    if not contents or len(contents) > MAX_FILE:
        raise ExcelImportError('حجم فایل اکسل معتبر نیست.')
    if not DEFUSEDXML:
        raise RuntimeError('Safe Excel import requires defusedxml.')
    # Reject unexpectedly large or encrypted ZIP packages before openpyxl processes XML.
    with ZipFile(BytesIO(contents)) as archive:
        entries = archive.infolist()
        if (len(entries) > 256 or sum(entry.file_size for entry in entries) > MAX_EXPANDED
                or any(entry.flag_bits & 1 for entry in entries)
                or 'xl/workbook.xml' not in archive.namelist()
                or any('vbaproject' in entry.filename.lower() for entry in entries)):
            raise ExcelImportError('فایل باید اکسل بدون ماکرو و در محدودهٔ مجاز باشد.')

    book = load_workbook(BytesIO(contents), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = next((item for item in book.worksheets if item.sheet_state == 'visible'), None)
        if sheet is None:
            raise ExcelImportError('شیت قابل نمایش در فایل وجود ندارد.')
        sheet.reset_dimensions()
        rows = sheet.iter_rows(max_row=XLSX_LAST_ROW, values_only=True)
        header_row = next(rows, ())
        if not header_row or all(value is None for value in header_row):
            raise ExcelImportError('ردیف اول شیت باید عنوان ستون‌ها باشد.')
        width = max(index for index, value in enumerate(header_row, 1) if value is not None)
        if width > MAX_COLUMNS:
            raise ExcelImportError('فایل حداکثر می‌تواند ۴۰ ستون داشته باشد.')
        headers = [str(_cell(value)).strip() if value is not None else '' for value in header_row[:width]]
        headers = [name or f'ستون {index}' for index, name in enumerate(headers, 1)]
        values = []
        snapshot_size = len(json.dumps({'sheet': sheet.title, 'headers': headers, 'rows': []}, ensure_ascii=False).encode('utf-8'))
        for row in rows:
            if any(value is not None for value in row[width:]):
                raise ExcelImportError('برای ستون‌های انتهایی در ردیف اول عنوان قرار دهید.')
            if any(value is not None for value in row):
                padded = [*row[:width], *([None] * max(0, width - len(row)))]
                cells = [_cell(value) for value in padded]
                snapshot_size += len(json.dumps(cells, ensure_ascii=False).encode('utf-8')) + (2 if values else 0)
                if snapshot_size > MAX_SNAPSHOT:
                    raise ExcelImportError('حجم دادهٔ استخراج‌شده از اکسل بیشتر از ۵۱۲ کیبی‌بایت است.')
                values.append(cells)
        if not values:
            raise ExcelImportError('فایل پس از سربرگ هیچ ردیف داده‌ای ندارد.')
        return ExcelTable(sheet=sheet.title, headers=headers, rows=values)
    finally:
        book.close()
