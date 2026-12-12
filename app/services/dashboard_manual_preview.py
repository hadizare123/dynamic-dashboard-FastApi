"""Conservative syntax guard for the manual preview, not a permissions boundary."""

import os
import re

from app.services.dashboard_query_builder import BuilderError


_WORD = re.compile(r"[\w$#]+")
_DOLLAR = re.compile(r"\$(?:[^\W\d]\w*)?\$")
_FORBIDDEN = frozenset("""
    ALTER ANALYZE ATTACH BACKUP BEGIN CALL CHECKPOINT COMMENT COMMIT COPY CREATE
    DBCC DECLARE DELETE DENY DETACH DISCARD DO DROP EXEC EXECUTE GRANT INSERT INTO
    KILL LISTEN LOAD LOCK MERGE NOTIFY OPENROWSET OPENQUERY OPENDATASOURCE
    PREPARE REASSIGN REFRESH REINDEX RELEASE RESET RESTORE REVOKE ROLLBACK
    SAVE SAVEPOINT SET SHUTDOWN TRUNCATE UNLISTEN UPDATE USE VACUUM WAITFOR
    FUNCTION PROCEDURE UPDLOCK XLOCK TABLOCKX
""".split())
_BAD_SQL = "پیش‌نمایش دستی فقط یک SELECT (با یا بدون WITH) را بدون دستور تغییر داده می‌پذیرد."


def check_manual_source(dialect, source_id):
    # SQL Server's ApplicationIntent=ReadOnly is routing, not write protection.
    if dialect == "mssql" and str(source_id) not in {
        item.strip() for item in os.getenv("DASHBOARD_MSSQL_MANUAL_PREVIEW_SOURCE_IDS", "").split(",")
    }:
        raise BuilderError("پیش‌نمایش SQL دستی برای این منبع SQL Server فعال نشده است؛ مدیر باید آن را با حساب فقط‌خواندنی فعال کند.")


def _quoted_end(sql, start, closing, *, escapes=False):
    i = start + 1
    while i < len(sql):
        if escapes and sql[i] == "\\":
            i += 2
        elif sql[i] == closing:
            if sql[i:i + 2] != closing * 2:
                return i + 1
            i += 2
        else:
            i += 1
    raise BuilderError(_BAD_SQL)


def _comment_end(sql, start, nested):
    depth = 1
    i = start + 2
    while i < len(sql):
        marker = sql[i:i + 2]
        if marker == "*/":
            depth -= 1
            if not depth:
                return i + 2
            i += 2
        elif nested and marker == "/*":
            depth += 1
            i += 2
        else:
            i += 1
    raise BuilderError(_BAD_SQL)


def _tokens(sql, dialect):
    i = 0
    while i < len(sql):
        c = sql[i]
        prefix = sql[i:i + 2].lower()
        if c in " \t\r\n\f\v":
            i += 1
            continue
        if prefix == "--":
            while i < len(sql) and sql[i] not in "\r\n":
                i += 1
            continue
        if prefix == "/*":
            i = _comment_end(sql, i, nested=dialect != "oracle")
            continue
        start = i
        dollar = _DOLLAR.match(sql, i) if c == "$" and dialect == "postgresql" else None
        if dollar:
            close = sql.find(dollar[0], dollar.end())
            if close < 0:
                raise BuilderError(_BAD_SQL)
            i, token = close + len(dollar[0]), '<quoted>'
        elif dialect == "oracle" and (prefix == "q'" or sql[i:i + 3].lower() == "nq'"):
            delimiter = i + (2 if prefix == "q'" else 3)
            if delimiter >= len(sql) or sql[delimiter].isspace() or sql[delimiter] == "'":
                raise BuilderError(_BAD_SQL)
            opening = sql[delimiter]
            closing = {"[": "]", "{": "}", "(": ")", "<": ">"}.get(opening, opening) + "'"
            close = sql.find(closing, delimiter + 1)
            if close < 0:
                raise BuilderError(_BAD_SQL)
            i, token = close + len(closing), '<quoted>'
        elif prefix == "e'" and dialect == "postgresql":
            i, token = _quoted_end(sql, i + 1, "'", escapes=True), '<quoted>'
        elif c in "'\"" or (c == "[" and dialect == "mssql"):
            i, token = _quoted_end(sql, i, "]" if c == "[" else c), '<quoted>'
        else:
            word = _WORD.match(sql, i)
            i, token = (word.end(), word[0].upper()) if word else (i + 1, c)
        yield start, i, token


def manual_select(sql, dialect):
    if "\0" in sql:
        raise BuilderError(_BAD_SQL)
    last = None
    depth = 0
    top_level_select = False
    semicolon = None
    for start, end, token in _tokens(sql, dialect):
        if (last is None and token not in {"SELECT", "WITH"}) or semicolon is not None:
            raise BuilderError(_BAD_SQL)
        if token in _FORBIDDEN:
            raise BuilderError(_BAD_SQL)
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                raise BuilderError(_BAD_SQL)
        elif token == "SELECT" and depth == 0:
            if top_level_select and last not in {"UNION", "INTERSECT", "EXCEPT", "MINUS", "ALL", "DISTINCT"}:
                raise BuilderError(_BAD_SQL)
            top_level_select = True
        elif token == ";":
            semicolon = (start, end)
        last = token
    if depth or not top_level_select:
        raise BuilderError(_BAD_SQL)
    # Oracle DBAPI expects SQL without the client's trailing terminator.
    if semicolon is not None:
        start, end = semicolon
        return sql[:start] + sql[end:]
    return sql
