from __future__ import annotations

import logging
import re
import warnings
from collections import UserDict
from types import ModuleType
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    Iterable,
    List,
    Literal,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Type,
    overload,
)

import numpy as np
from dateutil.parser import parse
from packaging import version

import great_expectations.exceptions as gx_exceptions
from great_expectations.compatibility import aws, sqlalchemy, trino
from great_expectations.compatibility.sqlalchemy import (
    Compiled,
    SQLCompiler,
)
from great_expectations.compatibility.sqlalchemy import (
    sqlalchemy as sa,
)
from great_expectations.compatibility.typing_extensions import override
from great_expectations.execution_engine import (
    PandasExecutionEngine,  # noqa: TC001 # FIXME CoP
    SqlAlchemyExecutionEngine,  # noqa: TC001 # FIXME CoP
)
from great_expectations.execution_engine.sqlalchemy_batch_data import (
    SqlAlchemyBatchData,
)
from great_expectations.execution_engine.sqlalchemy_dialect import (
    GXSqlDialect,
)
from great_expectations.execution_engine.util import check_sql_engine_dialect

try:
    import psycopg2  # noqa: F401 # FIXME CoP
    import sqlalchemy.dialects.postgresql.psycopg2 as sqlalchemy_psycopg2  # noqa: TID251 # FIXME CoP
except (ImportError, KeyError):
    sqlalchemy_psycopg2 = None  # type: ignore[assignment] # FIXME CoP

try:
    # The dialect module for psycopg (3); importing it does not import psycopg itself.
    import sqlalchemy.dialects.postgresql.psycopg as sqlalchemy_psycopg  # noqa: TID251 # dialect only
except (ImportError, KeyError):
    sqlalchemy_psycopg = None  # type: ignore[assignment] # absent before SQLAlchemy 2.0

try:
    import snowflake
except ImportError:
    snowflake = None


logger = logging.getLogger(__name__)

try:
    import sqlalchemy_dremio.pyodbc

    sqlalchemy.registry.register("dremio", "sqlalchemy_dremio.pyodbc", "dialect")
except ImportError:
    sqlalchemy_dremio = None

try:
    import clickhouse_sqlalchemy
except ImportError:
    clickhouse_sqlalchemy = None

try:
    import databricks.sqlalchemy as sqla_databricks
except (ImportError, AttributeError):
    sqla_databricks = None  # type: ignore[assignment] # FIXME CoP

_BIGQUERY_MODULE_NAME = "sqlalchemy_bigquery"


if TYPE_CHECKING:
    import pandas as pd
    from typing_extensions import TypeAlias

try:
    import teradatasqlalchemy.dialect
    import teradatasqlalchemy.types as teradatatypes
except ImportError:
    teradatasqlalchemy = None
    teradatatypes = None


UnexpectedIndexList: TypeAlias = List[Dict[str, Any]]


def _is_databricks_dialect(dialect: ModuleType | sa.Dialect | Type[sa.Dialect]) -> bool:
    """
    Check if the Databricks dialect is being provided.
    """
    if not sqla_databricks:
        return False
    try:
        if isinstance(dialect, sqla_databricks.DatabricksDialect):
            return True
        if hasattr(dialect, "DatabricksDialect"):
            return True
        if issubclass(dialect, sqla_databricks.DatabricksDialect):  # type: ignore[arg-type] # FIXME CoP
            return True
    except Exception:
        pass
    return False


def _regex_has_verbose_flag(regex: str) -> bool:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return bool(re.compile(regex).flags & re.VERBOSE)
        except re.error:
            return False


def get_dialect_regex_expression(  # noqa: C901, PLR0911, PLR0912, PLR0915 # FIXME CoP
    column: sa.Column | sa.ColumnClause,
    regex: str,
    dialect: ModuleType | Type[sa.Dialect] | sa.Dialect,
    positive: bool = True,
) -> sa.SQLColumnExpression | None:
    try:
        # postgres
        if issubclass(dialect.dialect, sa.dialects.postgresql.dialect):  # type: ignore[union-attr] # FIXME CoP
            if positive:
                return sqlalchemy.BinaryExpression(
                    column, sqlalchemy.literal(regex), sqlalchemy.custom_op("~")
                )
            else:
                return sqlalchemy.BinaryExpression(
                    column, sqlalchemy.literal(regex), sqlalchemy.custom_op("!~")
                )
    except AttributeError:
        pass

    try:
        # Oracle
        if issubclass(dialect.dialect, sa.dialects.oracle.dialect):  # type: ignore[union-attr, attr-defined] # FIXME CoP
            if positive:
                return sa.func.regexp_like(column, sqlalchemy.literal(regex))
            else:
                return sa.not_(sa.func.regexp_like(column, sqlalchemy.literal(regex)))
    except AttributeError:
        pass

    # databricks sql
    if _is_databricks_dialect(dialect):
        if positive:
            return sa.func.regexp_like(column, sqlalchemy.literal(regex))
        else:
            return sa.not_(sa.func.regexp_like(column, sqlalchemy.literal(regex)))

    # redshift
    # noinspection PyUnresolvedReferences
    try:
        if hasattr(dialect, "RedshiftDialect") or (
            aws.redshiftdialect and issubclass(dialect.dialect, aws.redshiftdialect.RedshiftDialect)  # type: ignore[union-attr] # FIXME CoP
        ):
            if positive:
                return sqlalchemy.BinaryExpression(
                    column, sqlalchemy.literal(regex), sqlalchemy.custom_op("~")
                )
            else:
                return sqlalchemy.BinaryExpression(
                    column, sqlalchemy.literal(regex), sqlalchemy.custom_op("!~")
                )
        else:
            pass
    except AttributeError:
        pass

    try:
        # MySQL and MySQL-compatible dialects (e.g. SingleStore).
        # Use MySQLDialect base class instead of sa.dialects.mysql.dialect because the latter
        # resolves to MySQLDialect_mysqldb, which is a sibling—not a parent—of third-party
        # dialects that subclass MySQLDialect directly.
        if issubclass(dialect.dialect, sa.dialects.mysql.base.MySQLDialect):  # type: ignore[union-attr] # FIXME CoP
            if positive:
                return sqlalchemy.BinaryExpression(
                    column, sqlalchemy.literal(regex), sqlalchemy.custom_op("REGEXP")
                )
            else:
                return sqlalchemy.BinaryExpression(
                    column,
                    sqlalchemy.literal(regex),
                    sqlalchemy.custom_op("NOT REGEXP"),
                )
    except AttributeError:
        pass

    try:
        # Snowflake
        if issubclass(
            dialect.dialect,  # type: ignore[union-attr] # FIXME CoP
            snowflake.sqlalchemy.snowdialect.SnowflakeDialect,
        ):
            match_count = sa.func.REGEXP_COUNT(column, sqlalchemy.literal(regex))
            if positive:
                return match_count > 0
            else:
                return match_count == 0
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        pass

    try:
        # Bigquery
        if hasattr(dialect, "BigQueryDialect"):
            if positive:
                return sa.func.REGEXP_CONTAINS(column, sqlalchemy.literal(regex))
            else:
                return sa.not_(sa.func.REGEXP_CONTAINS(column, sqlalchemy.literal(regex)))
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        logger.debug(
            "Unable to load BigQueryDialect dialect while running get_dialect_regex_expression in expectations.metrics.util",  # noqa: E501 # FIXME CoP
            exc_info=True,
        )
        pass

    try:
        # Trino
        # noinspection PyUnresolvedReferences
        if hasattr(dialect, "TrinoDialect") or (
            trino.trinodialect and isinstance(dialect, trino.trinodialect.TrinoDialect)
        ):
            if positive:
                return sa.func.regexp_like(column, sqlalchemy.literal(regex))
            else:
                return sa.not_(sa.func.regexp_like(column, sqlalchemy.literal(regex)))
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        pass

    try:
        # Clickhouse
        # noinspection PyUnresolvedReferences
        if hasattr(dialect, "ClickHouseDialect") or isinstance(
            dialect, clickhouse_sqlalchemy.drivers.base.ClickHouseDialect
        ):
            if positive:
                return sa.func.match(column, sqlalchemy.literal(regex))
            else:
                return sa.not_(sa.func.match(column, sqlalchemy.literal(regex)))
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        pass
    try:
        # Dremio
        if hasattr(dialect, "DremioDialect"):
            if positive:
                return sa.func.REGEXP_MATCHES(column, sqlalchemy.literal(regex))
            else:
                return sa.not_(sa.func.REGEXP_MATCHES(column, sqlalchemy.literal(regex)))
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        pass

    try:
        # Teradata
        if issubclass(dialect.dialect, teradatasqlalchemy.dialect.TeradataDialect):  # type: ignore[union-attr] # FIXME CoP
            if positive:
                return (
                    sa.func.REGEXP_SIMILAR(
                        column, sqlalchemy.literal(regex), sqlalchemy.literal("i")
                    )
                    == 1
                )
            else:
                return (
                    sa.func.REGEXP_SIMILAR(
                        column, sqlalchemy.literal(regex), sqlalchemy.literal("i")
                    )
                    == 0
                )
    except (AttributeError, TypeError):
        pass

    try:
        # sqlite
        # regex_match for sqlite introduced in sqlalchemy v1.4
        if issubclass(dialect.dialect, sa.dialects.sqlite.dialect) and version.parse(  # type: ignore[union-attr] # FIXME CoP
            sa.__version__
        ) >= version.parse("1.4"):
            if positive:
                return column.regexp_match(sqlalchemy.literal(regex))
            else:
                return sa.not_(column.regexp_match(sqlalchemy.literal(regex)))
        else:
            logger.debug(
                "regex_match is only enabled for sqlite when SQLAlchemy version is >= 1.4",
                exc_info=True,
            )
            pass
    except AttributeError:
        pass

    # Exasol
    # Detected by dialect name rather than by module or class: core sets no dialect module for
    # Exasol, so every caller substitutes the live dialect instance, and its `name` is the
    # stable handle -- the same value the metrics' own "not supported" message reads.
    # `REGEXP_LIKE` is an infix predicate on this dialect (`<expr> [NOT] REGEXP_LIKE
    # <pattern>`); the function form `REGEXP_LIKE(col, pattern)` is a parse error on the
    # server, so this is the MySQL `custom_op` shape, not `sa.func`.
    #
    # The caller's pattern is wrapped rather than passed through, because `REGEXP_LIKE` is a
    # whole-string match on this dialect and the metric's contract is a substring search: the
    # reference implementation of `column_values.match_regex` is
    # `column.astype(str).str.contains(regex)`, and pandas' `str.contains` is `re.search`.
    # Unwrapped, `V REGEXP_LIKE '^[A-Z]'` selects no row where `re.search` selects three, and
    # `ExpectColumnValuesToNotMatchRegex` then reports zero unexpected values -- a silent
    # success -- for a pattern that in fact matches.
    #
    # Three parts of the wrapping are load-bearing. None may be dropped:
    #   `(*LF)`     pins the engine's newline convention to LF-only, which is Python's. Exasol
    #               defaults to PCRE's `ANY` convention, under which `\r`, `\v`, `\f`, NEL
    #               (U+0085), LS (U+2028) and PS (U+2029) are all line breaks, so the caller's
    #               `.` refuses to cross any of them where Python's `.` excludes only `\n`.
    #               Without it -- scoped modifier, no verb -- `a.b` rejects each of `a\rb`,
    #               `a\vb`, `a\fb`, `a\x85b`, `a\u2028b` and `a\u2029b`, all of which
    #               `re.search` accepts. PCRE honours a newline verb only at the very start of
    #               the pattern, so this must lead the literal; it cannot move.
    #   `(?s:.*)`   so `.` matches a newline in the two wildcards this branch adds, and only
    #               there. The modifier must be scoped and must not be dropped:
    #                 - a leading global `(?s)` runs to the end of the enclosing group, which at
    #                   the top level is the end of the pattern, so it silently redefines the
    #                   caller's own `.`. Measured: under a global `(?s)` the pattern `a.b`
    #                   selects `a\nb`, which `re.search` rejects.
    #                 - dropping it stops the *wildcards* crossing a newline, so a value
    #                   containing one is judged unmatched: `.*B.*` selects `Bob` but not
    #                   `a\nB`, which `re.search("B")` matches.
    #   `(?:...)`   so a top-level alternation in the caller's pattern binds before the
    #               surrounding wildcards. Without it `a|x1` becomes `.*a|x1.*`, which selects
    #               one of seven probe values where `re.search` selects five. The group is
    #               non-capturing, so the caller's own group numbering and backreferences
    #               survive, and it confines any inline flag the caller sets -- a leading
    #               `(?i)` dies at its closing paren instead of leaking onto the trailing `.*`.
    #
    # Scoping the modifier without `(*LF)` is a net regression, not a partial fix: the global
    # `(?s)` masked the newline-convention divergence by making the caller's `.` match every
    # line break. Divergences from `re.search` over a 552-cell probe matrix (24 patterns x 23
    # values) against live Exasol 2026.2.0-nano.3 -- 16 for a global `(?s)`, 29 for `(?s:.*)`
    # alone, 29 for the equivalent `[\s\S]*` alone, 9 with `(*ANYCRLF)` in place of `(*LF)`,
    # and 5 for the form above. A seeded 4800-cell fuzz over generated patterns and generated
    # values, run in the same pass as the global-`(?s)` control, gives 0 for the form above and
    # 24 for the control. Neither probe is committed, so read these counts as the ordering they
    # establish and not as figures to reproduce -- a different cell set moves every one of them,
    # and the ordering is the part that chose this literal. What holds it in place instead are
    # two live-backend cases in the expectation module for `match_regex`:
    # `test_exasol_caller_dot_does_not_cross_a_newline` fails under a global `(?s)` and under a
    # scoped modifier with no `(*LF)`, and `test_exasol_added_wildcards_still_cross_a_newline`
    # fails if the modifier is deleted rather than scoped. Both are named in full in the
    # docstring of `test_get_dialect_regex_expression_renders_exasol_native_predicate`.
    #
    # Those 5 residual divergences are all one thing, and it is not the wrapping's doing:
    # Exasol's character classes are ASCII where Python's are Unicode, so `\s` rejects NEL, LS
    # and PS and `\d` and `\w` reject non-ASCII digits, all of which `re.search` accepts. It
    # reproduces under a global `(?s)`, under the wrapping above, and with no wrapping at all,
    # so no wrapping can close it -- do not read it as a defect in this literal. PCRE's `UCP`
    # verb is the lever, and it is deliberately not pulled here: it redefines `\w`, `\d`, `\s`
    # and `\b` for every pattern this dialect sees, which is a wider behaviour change than a
    # newline fix and needs its own fuzz over word-boundary and digit-class patterns. The verb
    # is named without its parenthesized spelling on purpose, so that grepping this file for
    # that spelling stays a reliable guard that it has not been added to the wrapping.
    #
    # Two further divergences from `re.search` are this dialect's, not the wrapping's, and are
    # called out so a later reader does not come back to this literal looking for them. Both
    # were verified to give the identical answer with no wrapping at all:
    #   - Exasol reads the empty string as NULL (`'' IS NULL` is true, `LENGTH('')` is NULL), so
    #     a zero-width pattern such as `^`, `$`, `a?` or `z*` selects no row for a value that is
    #     `''`, where `re.search` matches. That is the dialect's NULL semantics reaching a
    #     comparison that never happens, and it is why the probe matrix uses only non-NULL
    #     values -- a `''` cell measures NULL handling, not the wrapping.
    #   - An inline flag anywhere but the start of the pattern scopes differently: Python applies
    #     a mid-pattern flag to the whole pattern (and emits a DeprecationWarning for it), while
    #     PCRE applies it forward from where it appears, so `b+(?i)a` matches `Ba` in Python and
    #     not here. A *leading* flag agrees, which is the placement `(?:...)` above protects.
    #
    # `REGEXP_INSTR(column, regex) > 0` was rejected. It reads as a search and would leave the
    # pattern untouched, but it returns the *position* of a match and reports `0` when the
    # leftmost match is zero-length, so it answers a whole class of patterns contrary to
    # `re.search`: against `Alice`, each of `a?`, `z*`, `[0-9]*`, `\d*`, `^`, `$` and `x|`
    # yields `0`, and the empty pattern yields `NULL`.
    if getattr(dialect, "name", None) == GXSqlDialect.EXASOL.value:
        # In verbose mode a trailing `#` comment would otherwise run past the group's `)`.
        if _regex_has_verbose_flag(regex):
            substring_search = f"(*LF)(?s:.*)(?x:{regex}\n)(?s:.*)"
        else:
            substring_search = f"(*LF)(?s:.*)(?:{regex})(?s:.*)"
        if positive:
            return sqlalchemy.BinaryExpression(
                column,
                sqlalchemy.literal(substring_search),
                sqlalchemy.custom_op("REGEXP_LIKE"),
            )
        else:
            return sqlalchemy.BinaryExpression(
                column,
                sqlalchemy.literal(substring_search),
                sqlalchemy.custom_op("NOT REGEXP_LIKE"),
            )

    return None


def attempt_allowing_relative_error(dialect):
    # noinspection PyUnresolvedReferences
    detected_redshift: bool = aws.redshiftdialect and check_sql_engine_dialect(
        actual_sql_engine_dialect=dialect,
        candidate_sql_engine_dialect=aws.redshiftdialect.RedshiftDialect,
    )
    # noinspection PyTypeChecker
    detected_psycopg2: bool = sqlalchemy_psycopg2 is not None and check_sql_engine_dialect(
        actual_sql_engine_dialect=dialect,
        candidate_sql_engine_dialect=sqlalchemy_psycopg2.PGDialect_psycopg2,
    )
    # psycopg (3) is what a driverless postgresql:// URL selects from SQLAlchemy 2.1 on, so it
    # has to behave like psycopg2 here for that URL to behave the same across versions.
    detected_psycopg: bool = sqlalchemy_psycopg is not None and check_sql_engine_dialect(
        actual_sql_engine_dialect=dialect,
        candidate_sql_engine_dialect=sqlalchemy_psycopg.PGDialect_psycopg,
    )
    return detected_redshift or detected_psycopg2 or detected_psycopg


class CaseInsensitiveString(str):
    """
    A string that compares equal to another string regardless of case,
    unless it is quoted.
    """

    def __init__(self, string: str):
        # TODO: check if string is already a CaseInsensitiveString?
        self._original = string
        self._folded = (
            string.casefold()
        )  # Using casefold instead of lower for better Unicode handling
        self._quote_string = '"'

    @override
    def __eq__(self, other: CaseInsensitiveString | str | object):
        # First check if it's another CaseInsensitiveString to avoid recursion
        if isinstance(other, CaseInsensitiveString):
            if self.is_quoted() or other.is_quoted():
                return self._original == other._original
            return self._folded == other._folded

        # Handle mock ANY or similar objects that would claim equality with anything
        # Only for non-CaseInsensitiveString objects to avoid recursion
        # `NotImplemented` (an ordinary object declining the comparison) is not a claim of equality.
        if hasattr(other, "__eq__") and not isinstance(other, str):
            reflected = other.__eq__(self)
            if reflected is not NotImplemented and reflected:
                return True

        if self.is_quoted():
            return self._original == str(other)
        elif isinstance(other, str):
            return self._folded == other.casefold()
        else:
            return False

    def __hash__(self):  # type: ignore[explicit-override] # FIXME
        return hash(self._folded)

    @override
    def __str__(self) -> str:
        return self._original

    def is_quoted(self):
        return self._original.startswith(self._quote_string)


class CaseInsensitiveNameDict(UserDict):
    """Normal dict except it returns a case-insensitive string for any `name` key values."""

    def __init__(self, data: dict[str, Any]):
        self.data = data

    @override
    def __getitem__(self, key: Any) -> Any:
        item = self.data[key]
        if key == "name":
            logger.debug(f"CaseInsensitiveNameDict.__getitem__ - {key}:{item}")
            return CaseInsensitiveString(item)
        return item


def get_sqlalchemy_column_metadata(
    execution_engine: SqlAlchemyExecutionEngine,
    table_selectable: sqlalchemy.Select,
    schema_name: Optional[str] = None,
) -> Sequence[Mapping[str, Any]] | None:
    try:
        engine = execution_engine.engine
        inspector = execution_engine.get_inspector()

        # Determine selectable type once
        is_text_clause = sqlalchemy.TextClause and isinstance(  # type: ignore[truthy-function] # Optional imports can be falsy.
            table_selectable, sqlalchemy.TextClause
        )
        is_quoted_name = sqlalchemy.quoted_name and isinstance(  # type: ignore[truthy-function] # Optional imports can be falsy.
            table_selectable, sqlalchemy.quoted_name
        )
        table_name = str(table_selectable)

        # Fetch primary key info (skip for custom queries/TextClause)
        primary_key_columns: set[str] = set()
        if not is_text_clause:
            try:
                pk_constraint = inspector.get_pk_constraint(
                    table_name=table_name,
                    schema=schema_name,
                )
                primary_key_columns = set(pk_constraint.get("constrained_columns", []))
            except (
                sa.exc.NoSuchTableError,
                sa.exc.ProgrammingError,
                NotImplementedError,
                AttributeError,
            ) as e:
                logger.debug(f"Could not fetch primary key info for {table_name}: {e!r}")

        # Fetch column metadata
        columns = _get_columns_from_selectable(
            table_selectable,
            inspector,
            schema_name,
            is_text_clause,
            is_quoted_name,
        )

        # Use fallback for SQL Server/trino or when primary introspection fails
        if not columns:
            columns = column_reflection_fallback(
                selectable=table_selectable,
                dialect=engine.dialect,
                sqlalchemy_engine=engine,
                schema_name=schema_name,
            )
            logger.debug(f"fallback returned {len(columns)} columns")

        # Build result: copy columns, add PK info, apply dialect-specific formatting
        return _build_column_metadata_result(columns, primary_key_columns, execution_engine)
    except AttributeError as e:
        logger.debug(f"Error while introspecting columns: {e!r}", exc_info=e)
        return None


def _get_columns_from_selectable(
    table_selectable: sqlalchemy.Select,
    inspector: Any,
    schema_name: Optional[str],
    is_text_clause: bool,
    is_quoted_name: bool,
) -> Sequence[Dict[str, Any]]:
    """Extract column metadata from a selectable, using reflection fallback on failure."""
    try:
        if is_text_clause:
            # Custom SQL query - extract columns from the clause itself (SQLAlchemy 1.4+)
            if hasattr(table_selectable, "selected_columns"):
                return [
                    {"name": col.name, "type": col.type}
                    for col in table_selectable.selected_columns.values()
                ]
            # Pre-1.4 SQLAlchemy is no longer supported; fall back to reflection
            logger.debug("TextClause without selected_columns; using reflection fallback")
            return []

        if not is_quoted_name:
            logger.warning("unexpected table_selectable type")

        table_name = table_selectable if is_quoted_name else str(table_selectable)
        if inspector.dialect.name == GXSqlDialect.SQL_SERVER:
            # SQL Server matches object names by the database collation, not by quoting, so
            # quoting adds nothing to reflection there. It does break it on SQLAlchemy 2.1,
            # which maps the server's spelling of a table name back to the caller's with
            # `.lower()`: a quoted name does not lower-case, so one whose case differs from
            # the stored name is reported as missing.
            table_name = str(table_name)
        return inspector.get_columns(table_name=table_name, schema=schema_name)
    except (KeyError, AttributeError, sa.exc.NoSuchTableError, sa.exc.ProgrammingError) as exc:
        logger.debug(f"{type(exc).__name__} while introspecting columns", exc_info=exc)
        logger.info(f"While introspecting columns {exc!r}; attempting reflection fallback")
        return []  # Caller will use column_reflection_fallback


def _build_column_metadata_result(
    columns: Sequence[Dict[str, Any]],
    primary_key_columns: set[str],
    execution_engine: SqlAlchemyExecutionEngine,
) -> Sequence[Mapping[str, Any]]:
    """Build final column metadata with PK info and dialect-specific formatting."""
    # Copy columns to avoid mutating cached inspector data
    pk_columns_lower = {pk.casefold() for pk in primary_key_columns}
    result = [
        {
            **col,
            "primary_key": col.get("name", "").casefold() in pk_columns_lower,
        }
        for col in (c.copy() for c in columns)
    ]

    # Apply case-insensitive formatting for specific dialects
    from great_expectations.expectations.type_comparison import CASE_INSENSITIVE_DIALECTS

    dialect_name = execution_engine.dialect.name
    if dialect_name in CASE_INSENSITIVE_DIALECTS:
        for col in result:
            if col.get("type"):
                # column_reflection_fallback() returns plain strings
                # if inspector.get_columns() ever fails.
                if isinstance(col["type"], str):
                    type_str = col["type"]
                elif dialect_name == GXSqlDialect.SQL_SERVER:
                    type_str = type(col["type"]).__name__
                else:
                    type_str = str(col["type"].compile(dialect=execution_engine.dialect))
                col["type"] = CaseInsensitiveString(type_str)
        return [CaseInsensitiveNameDict(col) for col in result]

    return result


def column_reflection_fallback(  # noqa: C901, PLR0912, PLR0915 # FIXME CoP
    selectable: sqlalchemy.Select,
    dialect: sqlalchemy.Dialect,
    sqlalchemy_engine: sqlalchemy.Engine,
    schema_name: Optional[str] = None,
) -> List[Dict[str, str]]:
    """If we can't reflect the table, use a query to at least get column names."""
    if isinstance(sqlalchemy_engine.engine, sqlalchemy.Engine):
        connection = sqlalchemy_engine.engine.connect()
    else:
        connection = sqlalchemy_engine.engine

    # with sqlalchemy_engine.begin() as connection:
    with connection:
        col_info_dict_list: List[Dict[str, str]]
        # noinspection PyUnresolvedReferences
        if dialect.name.lower() == "mssql":
            # Get column names and types from the database
            # Reference: https://dataedo.com/kb/query/sql-server/list-table-columns-in-database
            tables_table_clause: sqlalchemy.TableClause = sa.table(  # type: ignore[assignment] # FIXME CoP
                "tables",
                sa.column("object_id"),
                sa.column("schema_id"),
                sa.column("name"),
                schema="sys",
            ).alias("sys_tables_table_clause")
            tables_table_query: sqlalchemy.Select = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    tables_table_clause.columns.object_id.label("object_id"),
                    sa.func.schema_name(tables_table_clause.columns.schema_id).label("schema_name"),
                    tables_table_clause.columns.name.label("table_name"),
                )
                .select_from(tables_table_clause)
                .alias("sys_tables_table_subquery")
            )
            columns_table_clause: sqlalchemy.TableClause = sa.table(  # type: ignore[assignment] # FIXME CoP
                "columns",
                sa.column("object_id"),
                sa.column("user_type_id"),
                sa.column("column_id"),
                sa.column("name"),
                sa.column("max_length"),
                sa.column("precision"),
                schema="sys",
            ).alias("sys_columns_table_clause")
            columns_table_query: sqlalchemy.Select = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    columns_table_clause.columns.object_id.label("object_id"),
                    columns_table_clause.columns.user_type_id.label("user_type_id"),
                    columns_table_clause.columns.column_id.label("column_id"),
                    columns_table_clause.columns.name.label("column_name"),
                    columns_table_clause.columns.max_length.label("column_max_length"),
                    columns_table_clause.columns.precision.label("column_precision"),
                )
                .select_from(columns_table_clause)
                .alias("sys_columns_table_subquery")
            )
            types_table_clause: sqlalchemy.TableClause = sa.table(  # type: ignore[assignment] # FIXME CoP
                "types",
                sa.column("user_type_id"),
                sa.column("name"),
                schema="sys",
            ).alias("sys_types_table_clause")
            types_table_query: sqlalchemy.Select = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    types_table_clause.columns.user_type_id.label("user_type_id"),
                    types_table_clause.columns.name.label("column_data_type"),
                )
                .select_from(types_table_clause)
                .alias("sys_types_table_subquery")
            )
            inner_join_conditions: sqlalchemy.BinaryExpression = sa.and_(  # type: ignore[assignment] # FIXME CoP
                *(tables_table_query.c.object_id == columns_table_query.c.object_id,)
            )
            outer_join_conditions: sqlalchemy.BinaryExpression = sa.and_(  # type: ignore[assignment] # FIXME CoP
                *(
                    columns_table_query.columns.user_type_id
                    == types_table_query.columns.user_type_id,
                )
            )
            col_info_query = (
                sa.select(
                    tables_table_query.c.schema_name,
                    tables_table_query.c.table_name,
                    columns_table_query.c.column_id,
                    columns_table_query.c.column_name,
                    types_table_query.c.column_data_type,
                    columns_table_query.c.column_max_length,
                    columns_table_query.c.column_precision,
                )
                .select_from(
                    tables_table_query.join(  # type: ignore[call-arg,arg-type] # FIXME CoP
                        right=columns_table_query,
                        onclause=inner_join_conditions,
                        isouter=False,
                    ).join(
                        right=types_table_query,
                        onclause=outer_join_conditions,
                        isouter=True,
                    )
                )
                .where(tables_table_query.c.table_name == selectable.name)  # type: ignore[attr-defined] # FIXME CoP
                .order_by(
                    tables_table_query.c.schema_name.asc(),
                    tables_table_query.c.table_name.asc(),
                    columns_table_query.c.column_id.asc(),
                )
            )
            col_info_tuples_list: List[tuple] = connection.execute(col_info_query).fetchall()  # type: ignore[assignment] # FIXME CoP
            col_info_dict_list = [
                {
                    "name": column_name,
                    # "type": getattr(type_module, column_data_type.upper())(),
                    "type": column_data_type.upper(),
                }
                for schema_name, table_name, column_id, column_name, column_data_type, column_max_length, column_precision in col_info_tuples_list  # noqa: E501 # FIXME CoP
            ]
        elif dialect.name.lower() == "trino":
            try:
                table_name = selectable.name  # type: ignore[attr-defined] # FIXME CoP
            except AttributeError:
                table_name = selectable
                if str(table_name).lower().startswith("select"):
                    rx = re.compile(r"^.* from ([\S]+)", re.I)
                    match = rx.match(str(table_name).replace("\n", ""))
                    if match:
                        table_name = match.group(1)
            schema_name = sqlalchemy_engine.dialect.default_schema_name

            tables_table: sa.Table = sa.Table(
                "tables",
                sa.MetaData(),
                schema="information_schema",
            )
            tables_table_query = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    sa.column("table_schema").label("schema_name"),
                    sa.column("table_name").label("table_name"),
                )
                .select_from(tables_table)
                .alias("information_schema_tables_table")
            )
            columns_table: sa.Table = sa.Table(
                "columns",
                sa.MetaData(),
                schema="information_schema",
            )
            columns_table_query = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    sa.column("column_name").label("column_name"),
                    sa.column("table_name").label("table_name"),
                    sa.column("table_schema").label("schema_name"),
                    sa.column("data_type").label("column_data_type"),
                )
                .select_from(columns_table)
                .alias("information_schema_columns_table")
            )
            conditions = sa.and_(
                *(
                    tables_table_query.c.table_name == columns_table_query.c.table_name,
                    tables_table_query.c.schema_name == columns_table_query.c.schema_name,
                )
            )
            col_info_query = (
                sa.select(  # type: ignore[assignment] # FIXME CoP
                    tables_table_query.c.schema_name,
                    tables_table_query.c.table_name,
                    columns_table_query.c.column_name,
                    columns_table_query.c.column_data_type,
                )
                .select_from(
                    tables_table_query.join(  # type: ignore[call-arg,arg-type] # FIXME CoP
                        right=columns_table_query, onclause=conditions, isouter=False
                    )
                )
                .where(
                    sa.and_(
                        *(
                            tables_table_query.c.table_name == table_name,
                            tables_table_query.c.schema_name == schema_name,
                        )
                    )
                )
                .order_by(
                    tables_table_query.c.schema_name.asc(),
                    tables_table_query.c.table_name.asc(),
                    columns_table_query.c.column_name.asc(),
                )
                .alias("column_info")
            )

            # in sqlalchemy > 2.0.0 this is a Subquery, which we need to convert into a Selectable
            if not col_info_query.supports_execution:
                col_info_query = sa.select(col_info_query)  # type: ignore[call-overload] # FIXME CoP

            col_info_tuples_list = connection.execute(col_info_query).fetchall()  # type: ignore[assignment] # FIXME CoP
            col_info_dict_list = [
                {
                    "name": column_name,
                    "type": column_data_type.upper(),
                }
                for schema_name, table_name, column_name, column_data_type in col_info_tuples_list
            ]
        else:
            # if a custom query was passed
            if sqlalchemy.TextClause and isinstance(selectable, sqlalchemy.TextClause):  # type: ignore[truthy-function] # FIXME CoP
                query: sqlalchemy.TextClause = selectable
            elif sqlalchemy.Table and isinstance(selectable, sqlalchemy.Table):  # type: ignore[truthy-function] # FIXME CoP
                query = sa.select(sa.text("*")).select_from(selectable).limit(1)
            else:  # noqa: PLR5501 # FIXME CoP
                # noinspection PyUnresolvedReferences
                if dialect.name.lower() == GXSqlDialect.REDSHIFT:
                    # Redshift needs schema-qualified table names
                    if schema_name:
                        qualified_table = f"{schema_name}.{selectable}"
                    else:
                        qualified_table = str(selectable)
                    query = sa.select(sa.text("*")).select_from(sa.text(qualified_table)).limit(1)  # type: ignore[assignment] # FIXME CoP
                else:
                    query = sa.select(sa.text("*")).select_from(sa.text(selectable)).limit(1)  # type: ignore[assignment,arg-type] # FIXME CoP

            result_object = connection.execute(query)
            # noinspection PyProtectedMember
            col_names: List[str] = result_object._metadata.keys  # type: ignore[assignment] # FIXME CoP
            col_info_dict_list = [{"name": col_name} for col_name in col_names]
        return col_info_dict_list


def get_dbms_compatible_metric_domain_kwargs(
    metric_domain_kwargs: dict,
    batch_columns_list: Sequence[str | sqlalchemy.quoted_name],
) -> dict:
    """
    This method checks "metric_domain_kwargs" and updates values of "Domain" keys based on actual "Batch" columns.  If
    column name in "Batch" column list is quoted, then corresponding column name in "metric_domain_kwargs" is also quoted.

    Args:
        metric_domain_kwargs: Original "metric_domain_kwargs" dictionary of attribute key-value pairs.
        batch_columns_list: Actual "Batch" column list (e.g., output of "table.columns" metric).

    Returns:
        metric_domain_kwargs: Updated "metric_domain_kwargs" dictionary with quoted column names, where appropriate.
    """  # noqa: E501 # FIXME CoP
    column_names: List[str | sqlalchemy.quoted_name]
    if "column" in metric_domain_kwargs:
        column_name: str | sqlalchemy.quoted_name = get_dbms_compatible_column_names(
            column_names=metric_domain_kwargs["column"],
            batch_columns_list=batch_columns_list,
        )
        metric_domain_kwargs["column"] = column_name
    elif "column_A" in metric_domain_kwargs and "column_B" in metric_domain_kwargs:
        column_A_name: str | sqlalchemy.quoted_name = metric_domain_kwargs["column_A"]
        column_B_name: str | sqlalchemy.quoted_name = metric_domain_kwargs["column_B"]
        column_names = [
            column_A_name,
            column_B_name,
        ]
        column_names = get_dbms_compatible_column_names(
            column_names=column_names,
            batch_columns_list=batch_columns_list,
        )
        (
            metric_domain_kwargs["column_A"],
            metric_domain_kwargs["column_B"],
        ) = column_names
    elif "column_list" in metric_domain_kwargs:
        column_names = metric_domain_kwargs["column_list"]
        column_names = get_dbms_compatible_column_names(
            column_names=column_names,
            batch_columns_list=batch_columns_list,
        )
        metric_domain_kwargs["column_list"] = column_names

    return metric_domain_kwargs


@overload
def get_dbms_compatible_column_names(
    column_names: str,
    batch_columns_list: Sequence[str | sqlalchemy.quoted_name],
    error_message_template: str = ...,
) -> str | sqlalchemy.quoted_name: ...


@overload
def get_dbms_compatible_column_names(
    column_names: List[str],
    batch_columns_list: Sequence[str | sqlalchemy.quoted_name],
    error_message_template: str = ...,
) -> List[str | sqlalchemy.quoted_name]: ...


def get_dbms_compatible_column_names(
    column_names: List[str] | str,
    batch_columns_list: Sequence[str | sqlalchemy.quoted_name],
    error_message_template: str = 'Error: The column "{column_name:s}" in BatchData does not exist.',  # noqa: E501 # FIXME CoP
) -> List[str | sqlalchemy.quoted_name] | str | sqlalchemy.quoted_name:
    """
    Case non-sensitivity is expressed in upper case by common DBMS backends and in lower case by SQLAlchemy, with any
    deviations enclosed with double quotes.

    SQLAlchemy enables correct translation to/from DBMS backends through "sqlalchemy.sql.elements.quoted_name" class
    where necessary by insuring that column names of correct type (i.e., "str" or "sqlalchemy.sql.elements.quoted_name")
    are returned by "sqlalchemy.inspect(sqlalchemy.engine.Engine).get_columns(table_name, schema)" ("table.columns"
    metric is based on this method).  Columns of precise type (string or "quoted_name" as appropriate) are returned.

    Args:
        column_names: Single string-valued column name or list of string-valued column names
        batch_columns_list: Properly typed column names (output of "table.columns" metric)
        error_message_template: String template to output error message if any column cannot be found in "Batch" object.

    Returns:
        Single property-typed column name object or list of property-typed column name objects (depending on input).
    """  # noqa: E501 # FIXME CoP
    normalized_typed_batch_columns_mappings: List[Tuple[str, str | sqlalchemy.quoted_name]] = (
        _verify_column_names_exist_and_get_normalized_typed_column_names_map(
            column_names=column_names,
            batch_columns_list=batch_columns_list,
            error_message_template=error_message_template,
        )
        or []
    )

    element: Tuple[str, str | sqlalchemy.quoted_name]
    typed_batch_column_names_list: List[str | sqlalchemy.quoted_name] = [
        element[1] for element in normalized_typed_batch_columns_mappings
    ]
    if isinstance(column_names, list):
        return typed_batch_column_names_list

    return typed_batch_column_names_list[0]


def verify_column_names_exist(
    column_names: List[str] | str,
    batch_columns_list: List[str | sqlalchemy.quoted_name],
    error_message_template: str = 'Error: The column "{column_name:s}" in BatchData does not exist.',  # noqa: E501 # FIXME CoP
) -> None:
    _ = _verify_column_names_exist_and_get_normalized_typed_column_names_map(
        column_names=column_names,
        batch_columns_list=batch_columns_list,
        error_message_template=error_message_template,
        verify_only=True,
    )


def _verify_column_names_exist_and_get_normalized_typed_column_names_map(  # noqa: C901 # FIXME CoP
    column_names: List[str] | str,
    batch_columns_list: Sequence[str | sqlalchemy.quoted_name],
    error_message_template: str = 'Error: The column "{column_name:s}" in BatchData does not exist.',  # noqa: E501 # FIXME CoP
    verify_only: bool = False,
) -> List[Tuple[str, str | sqlalchemy.quoted_name]] | None:
    """
    Insures that column name or column names (supplied as argument using "str" representation) exist in "Batch" object.

    Args:
        column_names: Single string-valued column name or list of string-valued column names
        batch_columns_list: Properly typed column names (output of "table.columns" metric)
        verify_only: Perform verification only (do not return normalized typed column names)
        error_message_template: String template to output error message if any column cannot be found in "Batch" object.

    Returns:
        List of tuples having mapping from string-valued column name to typed column name; None if "verify_only" is set.
    """  # noqa: E501 # FIXME CoP
    column_names_list: List[str]
    if isinstance(column_names, list):
        column_names_list = column_names
    else:
        column_names_list = [column_names]

    def _get_normalized_column_name_mapping_if_exists(
        column_name: str,
    ) -> Tuple[str, str | sqlalchemy.quoted_name] | None:
        typed_column_name_cursor: str | sqlalchemy.quoted_name
        for typed_column_name_cursor in batch_columns_list:
            if (
                (type(typed_column_name_cursor) == str)  # noqa: E721 # FIXME CoP
                and (column_name.casefold() == typed_column_name_cursor.casefold())
            ) or (column_name == str(typed_column_name_cursor)):
                return column_name, typed_column_name_cursor

            # Spark wraps dotted column names in backticks in the "table.column_types"
            # metric output (see `_get_spark_column_metadata`) so that Spark SQL does
            # not interpret the dot as nested-field access. Match the user's unwrapped
            # name against the backticked typed name and return the backticked form,
            # so downstream consumers (e.g. `F.col(...)`) receive a properly-escaped
            # identifier.  See community issue #11199.
            if (
                isinstance(typed_column_name_cursor, str)
                and typed_column_name_cursor.startswith("`")
                and typed_column_name_cursor.endswith("`")
                and len(typed_column_name_cursor) >= 2  # noqa: PLR2004 # Two backticks surround the name.
                and column_name.casefold() == typed_column_name_cursor[1:-1].casefold()
            ):
                return column_name, typed_column_name_cursor

            # use explicit identifier if passed in by user
            if isinstance(typed_column_name_cursor, str) and (
                (column_name.casefold().strip('"') == typed_column_name_cursor.casefold())
                or (column_name.casefold().strip("[]") == typed_column_name_cursor.casefold())
                or (column_name.casefold().strip("`") == typed_column_name_cursor.casefold())
            ):
                return column_name, column_name

        return None

    normalized_batch_columns_mappings: List[Tuple[str, str | sqlalchemy.quoted_name]] = []

    normalized_column_name_mapping: Tuple[str, str | sqlalchemy.quoted_name] | None
    column_name: str
    for column_name in column_names_list:
        normalized_column_name_mapping = _get_normalized_column_name_mapping_if_exists(
            column_name=column_name
        )
        if normalized_column_name_mapping is None:
            raise gx_exceptions.InvalidMetricAccessorDomainKwargsKeyError(
                message=error_message_template.format(column_name=column_name)
            )
        else:  # noqa: PLR5501 # FIXME CoP
            if not verify_only:
                normalized_batch_columns_mappings.append(normalized_column_name_mapping)

    return None if verify_only else normalized_batch_columns_mappings


def parse_value_set(value_set: Iterable) -> list:
    parsed_value_set = [parse(value) if isinstance(value, str) else value for value in value_set]
    return parsed_value_set


def _like_pattern_with_backslash_escapes(like_pattern: str, escape: str, dialect_name: str) -> str:
    """Rewrite a pattern written for ``ESCAPE '<escape>'`` as a backslash-escaped pattern.

    BigQuery, ClickHouse and SingleStore have no ESCAPE clause: all three escape the ``_`` and
    ``%`` wildcards, and the backslash itself, with a backslash inside the pattern. Translating
    the pattern keeps it matching the same rows as on the dialects that do have the clause: the
    character after ``escape`` is literal, and so is every other backslash, since only
    ``escape`` escapes.
    """
    translated: list[str] = []
    characters = iter(like_pattern)
    for character in characters:
        if character == escape:
            literal = next(characters, None)
            if literal is None:
                raise ValueError(  # noqa: TRY003 # FIXME CoP
                    f"like_pattern {like_pattern!r} ends in an unpaired escape character "
                    f"{escape!r}, so it cannot be translated for {dialect_name}. Follow the "
                    "escape character with the character it escapes, or double it to match "
                    "the escape character itself."
                )
        elif character == "\\":
            literal = character
        else:
            translated.append(character)
            continue
        translated.append(f"\\{literal}" if literal in ("_", "%", "\\") else literal)
    return "".join(translated)


def get_dialect_like_pattern_expression(  # noqa: C901, PLR0912, PLR0915 # FIXME CoP
    column: sa.Column,
    dialect: ModuleType,
    like_pattern: str,
    positive: bool = True,
    escape: str | None = None,
) -> sa.BinaryExpression | None:
    """Build a LIKE expression for the dialects that support one.

    ``escape`` names the character that removes the special meaning of the ``_`` and ``%``
    wildcards in ``like_pattern``, and is emitted as a SQL ``ESCAPE '<char>'`` clause. It is
    required to match those characters literally: dialects disagree about what an
    unannounced backslash means -- PostgreSQL treats it as an escape by default, SQLite
    treats it as an ordinary character, and Snowflake requires the clause to be stated --
    so a pattern relying on the default is not portable. ``None`` emits no clause, which is
    the behavior of every caller that does not ask for one.

    Prefer a character other than a backslash. Several dialects also treat a backslash
    specially inside string literals, before the pattern reaches LIKE at all -- Redshift
    rejects ``ESCAPE '\\'`` outright -- which is why the character is the caller's to choose
    rather than fixed.

    BigQuery, ClickHouse and SingleStore are the exceptions: none has an ``ESCAPE`` clause, and
    all three escape wildcards with a backslash inside the pattern, so for these dialects a
    pattern given with ``escape`` is translated to backslash escapes and no clause is emitted.
    A pattern given without ``escape`` is passed through unchanged on every dialect.
    """
    dialect_supported: bool = False
    # The name of the matched dialect when it has no ESCAPE clause, so ``escape`` is translated.
    escape_unsupported_by: str | None = None

    try:
        # Bigquery
        if hasattr(dialect, "BigQueryDialect"):
            dialect_supported = True
            escape_unsupported_by = "BigQuery"
    except (
        AttributeError,
        TypeError,
    ):  # TypeError can occur if the driver was not installed and so is None
        pass

    if hasattr(dialect, "dialect"):
        try:
            if issubclass(dialect.dialect, sa.dialects.sqlite.dialect):
                dialect_supported = True
        except AttributeError:
            pass
        try:
            if issubclass(dialect.dialect, sa.dialects.postgresql.dialect):
                dialect_supported = True
        except AttributeError:
            pass
        try:
            if issubclass(
                dialect.dialect,
                sa.dialects.oracle.base.OracleDialect,  # type: ignore[attr-defined] # Dynamic dialect export.
            ):
                dialect_supported = True
        except AttributeError:
            pass
        try:
            if issubclass(dialect.dialect, sa.dialects.mysql.base.MySQLDialect):
                dialect_supported = True
                if dialect.dialect.name == "singlestoredb":
                    escape_unsupported_by = "SingleStore"
        except AttributeError:
            pass
        try:
            if issubclass(dialect.dialect, sa.dialects.mssql.dialect):
                dialect_supported = True
        except AttributeError:
            pass

    if _is_databricks_dialect(dialect):
        dialect_supported = True

    try:
        if hasattr(dialect, "RedshiftDialect"):
            dialect_supported = True
    except (AttributeError, TypeError):
        pass

    # noinspection PyUnresolvedReferences
    if aws.redshiftdialect and isinstance(dialect, aws.redshiftdialect.RedshiftDialect):
        dialect_supported = True
    else:
        pass

    try:
        # noinspection PyUnresolvedReferences
        if hasattr(dialect, "TrinoDialect") or (
            trino.trinodialect and isinstance(dialect, trino.trinodialect.TrinoDialect)
        ):
            dialect_supported = True
    except (AttributeError, TypeError):
        pass

    try:
        # noinspection PyUnresolvedReferences
        if hasattr(dialect, "ClickHouseDialect") or isinstance(
            dialect, clickhouse_sqlalchemy.drivers.base.ClickHouseDialect
        ):
            dialect_supported = True
            escape_unsupported_by = "ClickHouse"
    except (AttributeError, TypeError):
        pass
    try:
        if hasattr(dialect, "SnowflakeDialect"):
            dialect_supported = True
    except (AttributeError, TypeError):
        pass

    try:
        if hasattr(dialect, "DremioDialect"):
            dialect_supported = True
    except (AttributeError, TypeError):
        pass

    try:
        if issubclass(dialect.dialect, teradatasqlalchemy.dialect.TeradataDialect):
            dialect_supported = True
    except (AttributeError, TypeError):
        pass

    if escape is not None and escape_unsupported_by is not None:
        # None of these dialects has an ESCAPE clause, and emitting one would be a syntax error.
        # All escape wildcards with a backslash inside the pattern itself, so translate the
        # pattern to that form instead, which matches the same rows.
        like_pattern = _like_pattern_with_backslash_escapes(
            like_pattern=like_pattern, escape=escape, dialect_name=escape_unsupported_by
        )
        escape = None

    if dialect_supported:
        try:
            if positive:
                return column.like(sqlalchemy.literal(like_pattern), escape=escape)
            else:
                return sa.not_(column.like(sqlalchemy.literal(like_pattern), escape=escape))
        except AttributeError:
            pass

    return None


def validate_distribution_parameters(  # noqa: C901, PLR0912, PLR0915 # FIXME CoP
    distribution, params
):
    """Ensures that necessary parameters for a distribution are present and that all parameters are sensical.

       If parameters necessary to construct a distribution are missing or invalid, this function raises ValueError\
       with an informative description. Note that 'loc' and 'scale' are optional arguments, and that 'scale'\
       must be positive.

       Args:
           distribution (string): \
               The scipy distribution name, e.g. normal distribution is 'norm'.
           params (dict or list): \
               The distribution shape parameters in a named dictionary or positional list form following the scipy \
               cdf argument scheme.

               params={'mean': 40, 'std_dev': 5} or params=[40, 5]

       Exceptions:
           ValueError: \
               With an informative description, usually when necessary parameters are omitted or are invalid.

    """  # noqa: E501 # FIXME CoP

    norm_msg = "norm distributions require 0 parameters and optionally 'mean', 'std_dev'."
    beta_msg = "beta distributions require 2 positive parameters 'alpha', 'beta' and optionally 'loc', 'scale'."  # noqa: E501 # FIXME CoP
    gamma_msg = (
        "gamma distributions require 1 positive parameter 'alpha' and optionally 'loc','scale'."
    )
    # poisson_msg = "poisson distributions require 1 positive parameter 'lambda' and optionally 'loc'."  # noqa: E501 # FIXME CoP
    uniform_msg = "uniform distributions require 0 parameters and optionally 'loc', 'scale'."
    chi2_msg = "chi2 distributions require 1 positive parameter 'df' and optionally 'loc', 'scale'."
    expon_msg = "expon distributions require 0 parameters and optionally 'loc', 'scale'."

    if distribution not in [
        "norm",
        "beta",
        "gamma",
        "poisson",
        "uniform",
        "chi2",
        "expon",
    ]:
        raise AttributeError(f"Unsupported  distribution provided: {distribution}")  # noqa: TRY003 # FIXME CoP

    if isinstance(params, dict):
        # `params` is a dictionary
        if params.get("std_dev", 1) <= 0 or params.get("scale", 1) <= 0:
            raise ValueError("std_dev and scale must be positive.")  # noqa: TRY003 # FIXME CoP

        # alpha and beta are required and positive
        if distribution == "beta" and (params.get("alpha", -1) <= 0 or params.get("beta", -1) <= 0):
            raise ValueError(f"Invalid parameters: {beta_msg}")  # noqa: TRY003 # FIXME CoP

        # alpha is required and positive
        elif distribution == "gamma" and params.get("alpha", -1) <= 0:
            raise ValueError(f"Invalid parameters: {gamma_msg}")  # noqa: TRY003 # FIXME CoP

        # lambda is a required and positive
        # elif distribution == 'poisson' and params.get('lambda', -1) <= 0:
        #    raise ValueError("Invalid parameters: %s" %poisson_msg)

        # df is necessary and required to be positive
        elif distribution == "chi2" and params.get("df", -1) <= 0:
            raise ValueError(f"Invalid parameters: {chi2_msg}:")  # noqa: TRY003 # FIXME CoP

    elif isinstance(params, (tuple, list)):
        scale = None

        # `params` is a tuple or a list
        if distribution == "beta":
            if len(params) < 2:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Missing required parameters: {beta_msg}")  # noqa: TRY003 # FIXME CoP
            if params[0] <= 0 or params[1] <= 0:
                raise ValueError(f"Invalid parameters: {beta_msg}")  # noqa: TRY003 # FIXME CoP
            if len(params) == 4:  # noqa: PLR2004 # FIXME CoP
                scale = params[3]
            elif len(params) > 4:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many parameters provided: {beta_msg}")  # noqa: TRY003 # FIXME CoP

        elif distribution == "norm":
            if len(params) > 2:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many parameters provided: {norm_msg}")  # noqa: TRY003 # FIXME CoP
            if len(params) == 2:  # noqa: PLR2004 # FIXME CoP
                scale = params[1]

        elif distribution == "gamma":
            if len(params) < 1:
                raise ValueError(f"Missing required parameters: {gamma_msg}")  # noqa: TRY003 # FIXME CoP
            if len(params) == 3:  # noqa: PLR2004 # FIXME CoP
                scale = params[2]
            if len(params) > 3:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many parameters provided: {gamma_msg}")  # noqa: TRY003 # FIXME CoP
            elif params[0] <= 0:
                raise ValueError(f"Invalid parameters: {gamma_msg}")  # noqa: TRY003 # FIXME CoP

        # elif distribution == 'poisson':
        #    if len(params) < 1:
        #        raise ValueError("Missing required parameters: %s" %poisson_msg)
        #   if len(params) > 2:
        #        raise ValueError("Too many parameters provided: %s" %poisson_msg)
        #    elif params[0] <= 0:
        #        raise ValueError("Invalid parameters: %s" %poisson_msg)

        elif distribution == "uniform":
            if len(params) == 2:  # noqa: PLR2004 # FIXME CoP
                scale = params[1]
            if len(params) > 2:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many arguments provided: {uniform_msg}")  # noqa: TRY003 # FIXME CoP

        elif distribution == "chi2":
            if len(params) < 1:
                raise ValueError(f"Missing required parameters: {chi2_msg}")  # noqa: TRY003 # FIXME CoP
            elif len(params) == 3:  # noqa: PLR2004 # FIXME CoP
                scale = params[2]
            elif len(params) > 3:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many arguments provided: {chi2_msg}")  # noqa: TRY003 # FIXME CoP
            if params[0] <= 0:
                raise ValueError(f"Invalid parameters: {chi2_msg}")  # noqa: TRY003 # FIXME CoP

        elif distribution == "expon":
            if len(params) == 2:  # noqa: PLR2004 # FIXME CoP
                scale = params[1]
            if len(params) > 2:  # noqa: PLR2004 # FIXME CoP
                raise ValueError(f"Too many arguments provided: {expon_msg}")  # noqa: TRY003 # FIXME CoP

        if scale is not None and scale <= 0:
            raise ValueError("std_dev and scale must be positive.")  # noqa: TRY003 # FIXME CoP

    else:
        raise ValueError(  # noqa: TRY003, TRY004 # FIXME CoP
            "params must be a dict or list, or use great_expectations.dataset.util.infer_distribution_parameters(data, distribution)"  # noqa: E501 # FIXME CoP
        )


def _scipy_distribution_positional_args_from_dict(distribution, params):
    """Helper function that returns positional arguments for a scipy distribution using a dict of parameters.

       See the `cdf()` function here https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.beta.html#Methods\
       to see an example of scipy's positional arguments. This function returns the arguments specified by the \
       scipy.stat.distribution.cdf() for that distribution.

       Args:
           distribution (string): \
               The scipy distribution name.
           params (dict): \
               A dict of named parameters.

       Raises:
           AttributeError: \
               If an unsupported distribution is provided.
    """  # noqa: E501 # FIXME CoP

    params["loc"] = params.get("loc", 0)
    if "scale" not in params:
        params["scale"] = 1

    if distribution == "norm":
        return params["mean"], params["std_dev"]
    elif distribution == "beta":
        return params["alpha"], params["beta"], params["loc"], params["scale"]
    elif distribution == "gamma":
        return params["alpha"], params["loc"], params["scale"]
    # elif distribution == 'poisson':
    #    return params['lambda'], params['loc']
    elif distribution == "uniform":
        return params["min"], params["max"]
    elif distribution == "chi2":
        return params["df"], params["loc"], params["scale"]
    elif distribution == "expon":
        return params["loc"], params["scale"]


def is_valid_continuous_partition_object(partition_object):
    """Tests whether a given object is a valid continuous partition object. See :ref:`partition_object`.

    :param partition_object: The partition_object to evaluate
    :return: Boolean
    """  # noqa: E501 # FIXME CoP
    if (
        (partition_object is None)
        or ("weights" not in partition_object)
        or ("bins" not in partition_object)
    ):
        return False

    if "tail_weights" in partition_object:
        if len(partition_object["tail_weights"]) != 2:  # noqa: PLR2004 # FIXME CoP
            return False
        comb_weights = partition_object["tail_weights"] + partition_object["weights"]
    else:
        comb_weights = partition_object["weights"]

    ## TODO: Consider adding this check to migrate to the tail_weights structure of partition objects  # noqa: E501 # FIXME CoP
    # if (partition_object['bins'][0] == -np.inf) or (partition_object['bins'][-1] == np.inf):
    #     return False

    # Expect one more bin edge than weight; all bin edges should be monotonically increasing; weights should sum to one  # noqa: E501 # FIXME CoP
    return (
        (len(partition_object["bins"]) == (len(partition_object["weights"]) + 1))
        and np.all(np.diff(partition_object["bins"]) > 0)
        and np.allclose(np.sum(comb_weights), 1.0)
    )


def _substitute_positional_parameters(query_template: str, compiled: SQLCompiler) -> str:
    """
    Substitute positional (?) parameters in query template.
    """
    param_values = [compiled.params[name] for name in compiled.positiontup or []]
    params = (repr(val) for val in param_values)
    query_as_string = re.sub(r"\?", lambda m: next(params), query_template)
    return query_as_string


def _substitute_pyformat_parameters(query_template: str, compiled: Compiled) -> str:
    """Substitute %(param_name)s parameters in query template."""
    query_as_string = query_template
    for param_name, param_value in compiled.params.items():
        # Match %(name)s or %(name:TYPE)s - BigQuery includes type annotations
        pattern = rf"%\({re.escape(param_name)}(?::[^)]+)?\)s"
        query_as_string = re.sub(pattern, repr(param_value), query_as_string)
    return query_as_string


def _substitute_colon_parameters(query_template: str, compiled: Compiled) -> str:
    """Substitute :param_name parameters in query template."""
    query_as_string = query_template
    for param_name, param_value in compiled.params.items():
        query_as_string = query_as_string.replace(f":{param_name}", repr(param_value))
    return query_as_string


def _detect_parameter_style(
    query_template: str, compiled: Compiled
) -> Literal["positional", "pyformat", "colon", "none_or_other"]:
    """
    Detect the SQL parameter placeholder style used in the compiled query.

    Returns one of: "positional", "pyformat", "colon", or "none_or_other"
    """
    if hasattr(compiled, "positiontup") and compiled.positiontup:
        return "positional"
    elif compiled.params and any(f"%({name}" in query_template for name in compiled.params):
        return "pyformat"
    elif compiled.params and any(f":{name}" in query_template for name in compiled.params):
        return "colon"
    else:
        return "none_or_other"


def _check_has_unsubstituted_params(
    query_as_string: str,
    compiled: Compiled,
) -> bool:
    """
    Check if any parameters are still unsubstituted in the query.

    Checks if all parameter values appear in the query (as their repr() forms).
    Also checks if parameter names appear in the query (for named placeholders),
    accounting for names that might appear within the substituted values.
    """
    if not compiled.params:
        return False

    # Check if all parameter values are present in the query
    for value in compiled.params.values():
        value_repr = repr(value)
        if value_repr not in query_as_string:
            # Value not found in query - substitution failed
            return True

    # Additional check: if parameter names appear in query (outside of any values),
    # this indicates named placeholders weren't substituted
    for name in compiled.params:
        if name in query_as_string:
            # Check if this name appears in ANY of the parameter values
            name_in_any_value = any(name in repr(value) for value in compiled.params.values())
            if not name_in_any_value:
                # Parameter name is in query but not in any value - it's unsubstituted
                return True

    return False


def _substitute_with_render_postcompile(
    engine: SqlAlchemyExecutionEngine,
    select_statement: sqlalchemy.Select,
) -> Tuple[str, Compiled]:
    """
    Compile SQL with render_postcompile and manually substitute parameters.

    Pros:
        - Produces queries directly copy-pasteable into SQL query editors

    Cons:
        - Requires manual parameter style detection and substitution logic
        - May fail for unknown bind parameter styles

    Returns:
        Tuple of (query_string, compiled_object)
    """
    compiled = select_statement.compile(
        engine.engine,
        compile_kwargs={"render_postcompile": True},
    )

    query_template = str(compiled)

    # Detect parameter style and substitute parameters
    parameter_style = _detect_parameter_style(query_template, compiled)

    if parameter_style == "positional":
        # Positional placeholders (?) - e.g. SQLite, Trino, SQL Server
        query_as_string = _substitute_positional_parameters(query_template, compiled)

    elif parameter_style == "pyformat":
        # Named parameters with %(param_name)s syntax - e.g. PostgreSQL, MySQL, BigQuery
        # BigQuery includes type annotations like %(name:FLOAT64)s
        query_as_string = _substitute_pyformat_parameters(query_template, compiled)

    elif parameter_style == "colon":
        # Named parameters with :param_name syntax - e.g. Databricks, Oracle
        query_as_string = _substitute_colon_parameters(query_template, compiled)

    else:  # parameter_style == "none_or_other"
        # No parameters to substitute, or unknown parameter style
        query_as_string = query_template

    return query_as_string, compiled


def _fallback_to_literal_binds(
    engine: SqlAlchemyExecutionEngine,
    select_statement: sqlalchemy.Select,
) -> str:
    """
    Fall back to literal_binds compilation.

    Pros:
        - Guaranteed to substitute bind parameters for all SQLAlchemy-supported dialects

    Cons:
        - Requires post-processing for SQL editor compatibility
        - May fail for unknown DB-API vs SQL editor syntax incompatibilities
    """
    compiled = select_statement.compile(
        engine.engine,
        compile_kwargs={"literal_binds": True},
    )
    query_as_string = str(compiled)

    # Unescape %% to % for SQL editor compatibility
    # PostgreSQL (psycopg2) and MySQL (mysqlclient) escape % as %% for Python driver
    dialect_name: str = engine.dialect_name
    if dialect_name in (GXSqlDialect.POSTGRESQL, GXSqlDialect.MYSQL, GXSqlDialect.REDSHIFT):
        query_as_string = query_as_string.replace("%%", "%")

    return query_as_string


def sqlalchemy_select_to_sql_string(
    engine: SqlAlchemyExecutionEngine, select_statement: sqlalchemy.Select
) -> str:
    """
    Compile SQL select statement with bound parameters rendered as literal values. Append semicolon.

    This function exists because SQLAlchemy does not guarantee a way to produce a
    valid SQL syntax string. SQLAlchemy's built-in literal_binds produces queries
    with driver-specific escaping that is intended for Python DB-API drivers, not SQL
    query editors. For example, psycopg2 (PostgreSQL driver) escapes '%' as '%%' for
    Python string formatting, so LIKE '%pattern%' becomes LIKE '%%pattern%%'. This is
    correct for Python but invalid SQL syntax.

    We use a two-step approach:
    1. Try render_postcompile with manual parameter substitution (produces SQL editor syntax)
    2. Fall back to literal_binds with post-processing if manual substitution fails

    This ensures users can copy-paste the resulting query directly into their SQL query
    editor without modification.

    Args:
        engine: SqlAlchemyExecutionEngine with connection to backend.
        select_statement: Select statement to compile into string.
    Returns:
        String representation of select_statement with parameters inlined,
        suitable for copy-pasting into a SQL query editor.
    """
    # Try render_postcompile with manual substitution first (avoids %% escaping)
    query_as_string, compiled = _substitute_with_render_postcompile(engine, select_statement)

    # Check if substitution failed and fall back to literal_binds if needed
    if _check_has_unsubstituted_params(query_as_string, compiled):
        query_as_string = _fallback_to_literal_binds(engine, select_statement)

    return query_as_string + ";"


def get_sqlalchemy_source_table_and_schema(
    engine: SqlAlchemyExecutionEngine,
    batch_id: Optional[str] = None,
) -> sa.Table:
    """
    Util method to return table name that is associated with current batch.

    This is used by `_sqlalchemy_map_condition_query()` which returns a query that allows users to return
    unexpected_index_values.

    Args:
        engine (SqlAlchemyExecutionEngine): Engine that is currently being used to calculate the Metrics
        batch_id (str): The Batch whose source table to return. The engine is shared by every
            Batch of its datasource, so when the metric's domain names a Batch that one is used;
            only without one does this fall back to the engine's most recently loaded Batch.
    Returns:
        SqlAlchemy Table that is the source table and schema.
    """  # noqa: E501 # FIXME CoP
    batch_data = None
    if batch_id is not None:
        batch_data = engine.batch_manager.batch_data_cache.get(batch_id)
    if batch_data is None:
        batch_data = engine.batch_manager.active_batch_data
    assert isinstance(batch_data, SqlAlchemyBatchData), (
        "`active_batch_data` not SqlAlchemyBatchData"
    )

    schema_name = batch_data.source_schema_name
    table_name = batch_data.source_table_name
    if table_name:
        return sa.Table(
            table_name,
            sa.MetaData(),
            schema=schema_name,
        )
    else:
        return batch_data.selectable


def get_unexpected_indices_for_multiple_pandas_named_indices(  # noqa: C901 # FIXME CoP
    domain_records_df: pd.DataFrame,
    unexpected_index_column_names: List[str],
    expectation_domain_column_list: List[str],
    exclude_unexpected_values: bool = False,
) -> UnexpectedIndexList:
    """
    Builds unexpected_index_list for Pandas Dataframe in situation where the named
    columns is also a named index. This method handles the case when there are multiple named indices.
    Args:
        domain_records_df: reference to Pandas dataframe
        unexpected_index_column_names: column_names for indices, either named index or unexpected_index_columns
        expectation_domain_column_list: list of columns that Expectation is being run on.

    Returns:
        List of Dicts that contain ID/PK values
    """  # noqa: E501 # FIXME CoP
    if not expectation_domain_column_list:
        raise gx_exceptions.MetricResolutionError(
            message="Error: The list of domain columns is currently empty. Please check your configuration.",  # noqa: E501 # FIXME CoP
            failed_metrics=["unexpected_index_list"],
        )

    domain_records_df_index_names: List[str] = domain_records_df.index.names  # type: ignore[assignment] # FIXME
    unexpected_indices: List[tuple[int | str, ...]] = list(domain_records_df.index)

    tuple_index: Dict[str, int] = dict()
    for column_name in unexpected_index_column_names:
        if column_name not in domain_records_df_index_names:
            raise gx_exceptions.MetricResolutionError(
                message=f"Error: The column {column_name} does not exist in the named indices. "
                f"Please check your configuration.",
                failed_metrics=["unexpected_index_list"],
            )
        else:
            tuple_index[column_name] = domain_records_df_index_names.index(column_name, 0)

    unexpected_index_list: UnexpectedIndexList = []

    if exclude_unexpected_values and len(unexpected_indices) != 0:
        primary_key_dict_list: dict[str, List[Any]] = {
            idx_col: [] for idx_col in unexpected_index_column_names
        }
        for index in unexpected_indices:
            for column_name in unexpected_index_column_names:
                primary_key_dict_list[column_name].append(index[tuple_index[column_name]])

        unexpected_index_list.append(primary_key_dict_list)

    else:
        for index in unexpected_indices:
            primary_key_dict: Dict[str, Any] = dict()
            for domain_column_name in expectation_domain_column_list:
                primary_key_dict[domain_column_name] = domain_records_df.at[
                    index, domain_column_name
                ]
                for column_name in unexpected_index_column_names:
                    primary_key_dict[column_name] = index[tuple_index[column_name]]
            unexpected_index_list.append(primary_key_dict)

    return unexpected_index_list


def get_unexpected_indices_for_single_pandas_named_index(
    domain_records_df: pd.DataFrame,
    unexpected_index_column_names: List[str],
    expectation_domain_column_list: List[str],
    exclude_unexpected_values: bool = False,
) -> UnexpectedIndexList:
    """
    Builds unexpected_index_list for Pandas Dataframe in situation where the named
    columns is also a named index. This method handles the case when there is a single named index.
    Args:
        domain_records_df: reference to Pandas dataframe
        unexpected_index_column_names: column_names for indices, either named index or unexpected_index_columns
        expectation_domain_column_list: list of columns that Expectation is being run on.

    Returns:
        List of Dicts that contain ID/PK values

    """  # noqa: E501 # FIXME CoP
    if not expectation_domain_column_list:
        return []
    unexpected_index_values_by_named_index: List[int | str] = list(domain_records_df.index)
    unexpected_index_list: UnexpectedIndexList = []
    if not (
        len(unexpected_index_column_names) == 1
        and unexpected_index_column_names[0] == domain_records_df.index.name
    ):
        raise gx_exceptions.MetricResolutionError(
            message=f"Error: The column {unexpected_index_column_names[0] if unexpected_index_column_names else '<no column specified>'} does not exist in the named indices. Please check your configuration",  # noqa: E501 # FIXME CoP
            failed_metrics=["unexpected_index_list"],
        )

    if exclude_unexpected_values and len(unexpected_index_values_by_named_index) != 0:
        primary_key_dict_list: dict[str, List[Any]] = {unexpected_index_column_names[0]: []}
        for index in unexpected_index_values_by_named_index:
            primary_key_dict_list[unexpected_index_column_names[0]].append(index)
        unexpected_index_list.append(primary_key_dict_list)

    else:
        for index in unexpected_index_values_by_named_index:
            primary_key_dict: Dict[str, Any] = dict()
            for domain_column in expectation_domain_column_list:
                primary_key_dict[domain_column] = domain_records_df.at[index, domain_column]
            column_name: str = unexpected_index_column_names[0]
            primary_key_dict[column_name] = index
            unexpected_index_list.append(primary_key_dict)

    return unexpected_index_list


def compute_unexpected_pandas_indices(  # noqa: C901 # FIXME CoP
    domain_records_df: pd.DataFrame,
    expectation_domain_column_list: List[str],
    result_format: Dict[str, Any],
    execution_engine: PandasExecutionEngine,
    metrics: Dict[str, Any],
) -> UnexpectedIndexList:
    """
    Helper method to compute unexpected_index_list for PandasExecutionEngine. Handles logic needed for named indices.

    Args:
        domain_records_df: DataFrame of data we are currently running Expectation on.
        expectation_domain_column_list: list of columns that we are running Expectation on. It can be one column.
        result_format: configuration that contains `unexpected_index_column_names`
                expectation_domain_column_list: list of columns that we are running Expectation on. It can be one column.
        execution_engine: PandasExecutionEngine
        metrics: dict of currently available metrics

    Returns:
        list of unexpected_index_list values. It can either be a list of dicts or a list of numbers (if using default index).

    """  # noqa: E501 # FIXME CoP
    unexpected_index_column_names: List[str]
    unexpected_index_list: UnexpectedIndexList
    exclude_unexpected_values: bool = result_format.get("exclude_unexpected_values", False)

    if domain_records_df.index.name is not None:
        unexpected_index_column_names = result_format.get(
            "unexpected_index_column_names", [domain_records_df.index.name]
        )
        unexpected_index_list = get_unexpected_indices_for_single_pandas_named_index(
            domain_records_df=domain_records_df,
            unexpected_index_column_names=unexpected_index_column_names,
            expectation_domain_column_list=expectation_domain_column_list,
            exclude_unexpected_values=exclude_unexpected_values,
        )
    # multiple named indices
    elif domain_records_df.index.names[0] is not None:
        unexpected_index_column_names = result_format.get(
            "unexpected_index_column_names", list(domain_records_df.index.names)
        )
        unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
            domain_records_df=domain_records_df,
            unexpected_index_column_names=unexpected_index_column_names,
            expectation_domain_column_list=expectation_domain_column_list,
            exclude_unexpected_values=exclude_unexpected_values,
        )
    # named columns
    elif result_format.get("unexpected_index_column_names"):
        unexpected_index_column_names = result_format["unexpected_index_column_names"]
        unexpected_index_list = []
        unexpected_indices: List[int | str] = list(domain_records_df.index)

        if (
            exclude_unexpected_values
            and len(unexpected_indices) != 0
            and len(unexpected_index_column_names) != 0
        ):
            primary_key_dict_list: dict[str, List[Any]] = {
                idx_col: [] for idx_col in unexpected_index_column_names
            }
            for index in unexpected_indices:
                for column_name in unexpected_index_column_names:
                    column_name = get_dbms_compatible_column_names(  # noqa: PLW2901 # FIXME CoP
                        column_names=column_name,
                        batch_columns_list=metrics["table.columns"],
                        error_message_template='Error: The unexpected_index_column "{column_name:s}" does not exist in Dataframe. Please check your configuration and try again.',  # noqa: E501 # FIXME CoP
                    )
                    primary_key_dict_list[column_name].append(
                        domain_records_df.at[index, column_name]
                    )
            unexpected_index_list.append(primary_key_dict_list)

        else:
            for index in unexpected_indices:
                primary_key_dict: Dict[str, Any] = dict()
                assert expectation_domain_column_list, (
                    "`expectation_domain_column_list` was not provided"
                )
                for domain_column_name in expectation_domain_column_list:
                    primary_key_dict[domain_column_name] = domain_records_df.at[
                        index, domain_column_name
                    ]
                    for column_name in unexpected_index_column_names:
                        column_name = get_dbms_compatible_column_names(  # noqa: PLW2901 # FIXME CoP
                            column_names=column_name,
                            batch_columns_list=metrics["table.columns"],
                            error_message_template='Error: The unexpected_index_column "{column_name:s}" does not exist in Dataframe. Please check your configuration and try again.',  # noqa: E501 # FIXME CoP
                        )
                        primary_key_dict[column_name] = domain_records_df.at[index, column_name]
                unexpected_index_list.append(primary_key_dict)

    else:
        unexpected_index_list = list(domain_records_df.index)

    return unexpected_index_list
