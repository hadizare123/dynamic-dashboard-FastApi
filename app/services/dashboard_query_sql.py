"""Check PostgreSQL named binds without connecting to a data source."""

import re

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import dialect


# تکرار پارامترها را نگه می‌داریم تا حضور همان نام در کامنت هم تشخیص داده شود.
_BIND_DIALECT = dialect(paramstyle="qmark")
_NON_CODE = re.compile(
    r"""--[^\r\n]*|/\*|(?<![\w$])[Ee]'(?:[^'\\]|\\[\s\S]|'')*(?:'|\Z)|"""
    r"""'(?:[^']|'')*(?:'|\Z)|"(?:[^"]|"")*(?:"|\Z)|(?<![\w$])\$(?:[^\W\d]\w*)?\$"""
)
_BLOCK_COMMENT_DELIMITER = re.compile(r"/\*|\*/")
_BIND_BEFORE_CAST = re.compile(
    r"(?<![:\w$\\]):([A-Za-z_][A-Za-z0-9_]*)(?=::)"
)


def _mask_non_code(sql_text: str) -> str:
    """Hide literals and comments while preserving boundaries in the SQL code."""
    parts = []
    end = 0

    while match := _NON_CODE.search(sql_text, end):
        parts.append(sql_text[end:match.start()])
        token = match.group()
        end = match.end()

        if token == "/*":
            depth = 1
            # PostgreSQL از کامنت‌های بلوکی تودرتو پشتیبانی می‌کند.
            while depth:
                boundary = _BLOCK_COMMENT_DELIMITER.search(sql_text, end)
                if boundary is None:
                    end = len(sql_text)
                    break

                end = boundary.end()
                depth += 1 if boundary.group() == "/*" else -1

        elif token.startswith("$"):
            close = sql_text.find(token, end)
            end = close + len(token) if close != -1 else len(sql_text)

        parts.append(" ")

    parts.append(sql_text[end:])
    return "".join(parts)


def sql_bind_names(sql_text: str) -> set[str]:
    code = _mask_non_code(sql_text)
    bad_cast = _BIND_BEFORE_CAST.search(code)

    if bad_cast:
        name = bad_cast.group(1)
        raise ValueError(
            f"پارامتر :{name} را به‌شکل CAST(:{name} AS date) "
            f"بنویسید، نه :{name}::date."
        )

    binds = text(sql_text).compile(dialect=_BIND_DIALECT).positiontup

    if code != sql_text and binds != text(code).compile(
            dialect=_BIND_DIALECT
    ).positiontup:
        raise ValueError(
            "پارامتر SQL باید بیرون از رشته، نام نقل‌قول‌دار و کامنت باشد. "
            r"اگر :name بخشی از متن است، از \:name استفاده کنید."
        )

    return set(binds or ())
