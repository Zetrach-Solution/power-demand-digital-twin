"""Database access. Nothing outside this package builds a psql command line.

`dt.db.sql` is psycopg's `psycopg.sql` (SQL, Identifier, Literal, Placeholder and their compositions), for a caller that
composes a name into a statement: the driver stays behind this package (import-linter's `db-layer` contract), and it is
imported when first used, as the client imports psycopg."""

from typing import Any

from dt.db.client import (
    bind,
    conninfo,
    container,
    copy_from_csv,
    describe,
    dsn,
    execute,
    frame,
    psql,
    rows,
    text,
)

__all__ = [
    "text",
    "rows",
    "frame",
    "execute",
    "bind",
    "copy_from_csv",
    "psql",
    "container",
    "dsn",
    "conninfo",
    "describe",
    "sql",
]


def __getattr__(name: str) -> Any:
    if name == "sql":
        from psycopg import sql

        return sql
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
