from __future__ import annotations

import contextlib
import importlib
import random
import sys
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Final, List, Union
from unittest import mock
from unittest.mock import create_autospec, patch

import pytest
import sqlalchemy.dialects.mysql  # ensure the submodule is importable for _MySQLSub
import sqlalchemy.dialects.oracle
from _pytest import monkeypatch

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

import great_expectations.exceptions as gx_exceptions
from great_expectations.compatibility import sqlalchemy  # type: ignore[no-redef] # Shim alias.
from great_expectations.compatibility.sqlalchemy import (
    Dialect,
    Engine,
)
from great_expectations.compatibility.sqlalchemy import (
    sqlalchemy as sa,
)
from great_expectations.data_context.util import file_relative_path
from great_expectations.exceptions import MetricResolutionError
from great_expectations.execution_engine import SqlAlchemyExecutionEngine
from great_expectations.expectations.metrics import util as metrics_util
from great_expectations.expectations.metrics.util import (
    CaseInsensitiveString,
    _build_column_metadata_result,
    column_reflection_fallback,
    get_dbms_compatible_metric_domain_kwargs,
    get_dialect_like_pattern_expression,
    get_dialect_regex_expression,
    get_sqlalchemy_source_table_and_schema,
    get_unexpected_indices_for_multiple_pandas_named_indices,
    get_unexpected_indices_for_single_pandas_named_index,
    sqlalchemy_select_to_sql_string,
)
from tests.test_utils import (
    get_awsathena_connection_url,
    get_bigquery_connection_url,
    get_default_mysql_url,
    get_default_postgres_url,
    get_default_sql_server_url,
    get_default_trino_url,
    get_redshift_connection_url,
    get_snowflake_connection_url,
)

if TYPE_CHECKING:
    import pandas as pd

# The following class allows for declarative instantiation of base class for SqlAlchemy. Adopted from  # noqa: E501 # FIXME CoP
# https://docs.sqlalchemy.org/en/14/faq/sqlexpressions.html#rendering-postcompile-parameters-as-bound-parameters

Base: Any = sqlalchemy.declarative_base()  # type: ignore[attr-defined]  # compat re-exports it from sqlalchemy.orm


class A(Base):
    __tablename__ = "a"
    id = sa.Column(sa.Integer, primary_key=True)
    data = sa.Column(sa.String)


def select_with_post_compile_statements() -> sqlalchemy.Select:
    test_id: str = "00000000"
    return sa.select(A).where(A.data == test_id)


def _compare_select_statement_with_converted_string(engine) -> None:
    """
    Helper method used to do the call to sqlalchemy_select_to_sql_string()
    and compare with expected value.
    Args:
        engine (ExecutionEngine): SqlAlchemyExecutionEngine with connection to backend under test
    """
    select_statement: sqlalchemy.Select = select_with_post_compile_statements()
    returned_string = sqlalchemy_select_to_sql_string(
        engine=engine, select_statement=select_statement
    )
    assert returned_string == ("SELECT a.id, a.data \nFROM a \nWHERE a.data = '00000000';")


@pytest.fixture
def unexpected_index_list_one_index_column():
    return [
        {"animals": "cat", "pk_1": 0},
        {"animals": "fish", "pk_1": 1},
        {"animals": "dog", "pk_1": 2},
        {"animals": "giraffe", "pk_1": 3},
        {"animals": "lion", "pk_1": 4},
        {"animals": "zebra", "pk_1": 5},
    ]


@pytest.fixture
def unexpected_index_list_one_index_column_without_column_values():
    return [
        {"pk_1": [0, 1, 2, 3, 4, 5]},
    ]


@pytest.fixture
def unexpected_index_list_two_index_columns():
    return [
        {"animals": "cat", "pk_1": 0, "pk_2": "zero"},
        {"animals": "fish", "pk_1": 1, "pk_2": "one"},
        {"animals": "dog", "pk_1": 2, "pk_2": "two"},
        {"animals": "giraffe", "pk_1": 3, "pk_2": "three"},
        {"animals": "lion", "pk_1": 4, "pk_2": "four"},
        {"animals": "zebra", "pk_1": 5, "pk_2": "five"},
    ]


@pytest.fixture
def unexpected_index_list_two_index_columns_without_column_values():
    return [
        {
            "pk_1": [0, 1, 2, 3, 4, 5],
            "pk_2": ["zero", "one", "two", "three", "four", "five"],
        },
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_name,connection_string",
    [
        (
            "sqlite",
            f"sqlite:///{file_relative_path(__file__, '../../test_sets/metrics_test.db')}",
        ),
        ("postgresql", get_default_postgres_url()),
        ("mysql", get_default_mysql_url()),
        ("mssql", get_default_sql_server_url()),
        ("trino", get_default_trino_url()),
        ("redshift", get_redshift_connection_url()),
        ("snowflake", get_snowflake_connection_url()),
    ],
)
def test_sql_statement_conversion_to_string_for_backends(
    backend_name: str, connection_string: str, test_backends: List[str]
):
    if backend_name in test_backends:
        engine = SqlAlchemyExecutionEngine(connection_string=connection_string)
        _compare_select_statement_with_converted_string(engine=engine)
    else:
        pytest.skip(f"skipping sql statement conversion test for : {backend_name}")


@pytest.mark.unit
def test_sql_statement_conversion_to_string_awsathena(test_backends):
    if "awsathena" in test_backends:
        monkeypatch.setenv("ATHENA_STAGING_S3", "s3://test-staging/")
        monkeypatch.setenv("ATHENA_DB_NAME", "test_db_name")
        monkeypatch.setenv("ATHENA_TEN_TRIPS_DB_NAME", "test_ten_trips_db_name")
        connection_string = get_awsathena_connection_url()
        engine = SqlAlchemyExecutionEngine(connection_string=connection_string)
        _compare_select_statement_with_converted_string(engine=engine)
    else:
        pytest.skip("skipping sql statement conversion test for : awsathena")


@pytest.mark.unit
def test_sql_statement_conversion_to_string_bigquery(test_backends):
    """
    Bigquery backend returns a slightly different query
    """
    if "bigquery" in test_backends:
        monkeypatch.setenv("GE_TEST_GCP_PROJECT", "ge-oss")
        connection_string = get_bigquery_connection_url()
        engine = SqlAlchemyExecutionEngine(connection_string=connection_string)
        select_statement: sqlalchemy.Select = select_with_post_compile_statements()
        returned_string = sqlalchemy_select_to_sql_string(
            engine=engine, select_statement=select_statement
        )
        assert returned_string == (
            "SELECT `a`.`id`, `a`.`data` \nFROM `a` \nWHERE `a`.`data` = '00000000';"
        )
    else:
        pytest.skip("skipping sql statement conversion test for : bigquery")


@pytest.mark.unit
def test_get_unexpected_indices_for_single_pandas_named_index_named_unexpected_index_columns(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1"]

    unexpected_index_list = get_unexpected_indices_for_single_pandas_named_index(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column


@pytest.mark.unit
def test_get_unexpected_indices_for_single_pandas_named_index_named_unexpected_index_columns_without_column_values(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column_without_column_values,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1"]

    unexpected_index_list = get_unexpected_indices_for_single_pandas_named_index(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
        exclude_unexpected_values=True,  # the new argument
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column_without_column_values


@pytest.mark.unit
def test_get_unexpected_indices_for_single_pandas_named_index(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = [updated_dataframe.index.name]

    unexpected_index_list = get_unexpected_indices_for_single_pandas_named_index(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column


@pytest.mark.unit
def test_get_unexpected_indices_for_single_pandas_named_index_without_column_values(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column_without_column_values,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = [updated_dataframe.index.name]

    unexpected_index_list = get_unexpected_indices_for_single_pandas_named_index(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
        exclude_unexpected_values=True,  # the new argument
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column_without_column_values


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_two_index_columns,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = list(updated_dataframe.index.names)

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
    )
    assert unexpected_index_list == unexpected_index_list_two_index_columns


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_without_column_values(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_two_index_columns_without_column_values,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = list(updated_dataframe.index.names)

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
        exclude_unexpected_values=True,  # the new argument
    )
    assert unexpected_index_list == unexpected_index_list_two_index_columns_without_column_values


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_columns(
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_two_index_columns,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1", "pk_2"]

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
    )
    assert unexpected_index_list == unexpected_index_list_two_index_columns


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_columns_without_column_values(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_two_index_columns_without_column_values,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1", "pk_2"]

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
        exclude_unexpected_values=True,  # the new argument
    )
    assert unexpected_index_list == unexpected_index_list_two_index_columns_without_column_values


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_columns_one_column(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1"]

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_columns_one_column_without_column_values(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
    unexpected_index_list_one_index_column_without_column_values,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["pk_1"]

    unexpected_index_list = get_unexpected_indices_for_multiple_pandas_named_indices(
        domain_records_df=updated_dataframe,
        unexpected_index_column_names=unexpected_index_column_names,
        expectation_domain_column_list=expectation_domain_column_list,
        exclude_unexpected_values=True,  # the new argument
    )
    assert unexpected_index_list == unexpected_index_list_one_index_column_without_column_values


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_columns_wrong_column(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list: List[str] = ["animals"]
    unexpected_index_column_names: List[str] = ["i_dont_exist"]
    with pytest.raises(MetricResolutionError) as e:
        get_unexpected_indices_for_multiple_pandas_named_indices(
            domain_records_df=updated_dataframe,
            unexpected_index_column_names=unexpected_index_column_names,
            expectation_domain_column_list=expectation_domain_column_list,
        )
    assert e.value.message == (
        "Error: The column i_dont_exist does not exist in the named indices. Please "
        "check your configuration."
    )


@pytest.mark.unit
def test_get_unexpected_indices_for_multiple_pandas_named_indices_named_unexpected_index_wrong_domain(  # noqa: E501 # FIXME CoP
    pandas_animals_dataframe_for_unexpected_rows_and_index,
):
    dataframe: pd.DataFrame = pandas_animals_dataframe_for_unexpected_rows_and_index
    updated_dataframe: pd.DataFrame = dataframe.set_index(["pk_1", "pk_2"])
    expectation_domain_column_list = []
    unexpected_index_column_names = ["pk_1"]
    with pytest.raises(MetricResolutionError) as e:
        get_unexpected_indices_for_multiple_pandas_named_indices(
            domain_records_df=updated_dataframe,
            unexpected_index_column_names=unexpected_index_column_names,
            expectation_domain_column_list=expectation_domain_column_list,
        )
    assert e.value.message == (
        "Error: The list of domain columns is currently empty. Please check your configuration."
    )


@pytest.fixture
def column_names_all_lowercase() -> list[str]:
    return [
        "artists",
        "healthcare_workers",
        "engineers",
        "lawyers",
        "scientists",
    ]


@pytest.fixture
def column_names_all_uppercase(column_names_all_lowercase: list[str]) -> list[str]:
    name: str
    return [name.upper() for name in column_names_all_lowercase]


@pytest.mark.unit
def test_get_dbms_compatible_metric_domain_column_kwargs_column_not_found(
    sa, column_names_all_lowercase: list[str]
):
    test_column_names: list[str] = column_names_all_lowercase
    with pytest.raises(gx_exceptions.InvalidMetricAccessorDomainKwargsKeyError) as eee:
        _ = get_dbms_compatible_metric_domain_kwargs(
            metric_domain_kwargs={"column": "non_existent_column"},
            batch_columns_list=test_column_names,
        )
    assert str(eee.value) == 'Error: The column "non_existent_column" in BatchData does not exist.'


@pytest.mark.unit
@pytest.mark.parametrize(
    [
        "input_column_name",
        "output_column_name",
        "confirm_not_equal_column_name",
    ],
    [
        pytest.param(
            "SHOULD_NOT_BE_QUOTED",
            "SHOULD_NOT_BE_QUOTED",
            None,
            id="column_does_not_need_to_be_quoted",
        ),
        pytest.param(
            "should_be_quoted",
            sqlalchemy.quoted_name(value="should_be_quoted", quote=True),
            "SHOULD_NOT_BE_QUOTED",
            id="column_must_be_quoted",
        ),
    ],
)
def test_get_dbms_compatible_metric_domain_column_kwargs(
    sa,
    column_names_all_uppercase: list[str],
    input_column_name: str,
    output_column_name: Union[str, sqlalchemy.quoted_name],
    confirm_not_equal_column_name: Union[str, sqlalchemy.quoted_name],
):
    not_quoted_column_name = "SHOULD_NOT_BE_QUOTED"
    quoted_column_name: sqlalchemy.quoted_name = sqlalchemy.quoted_name(
        value="should_be_quoted", quote=True
    )
    test_column_names: list[str] = column_names_all_uppercase + [
        not_quoted_column_name,
        quoted_column_name,
    ]

    metric_domain_kwargs: dict

    metric_domain_kwargs = get_dbms_compatible_metric_domain_kwargs(
        metric_domain_kwargs={"column": input_column_name},
        batch_columns_list=test_column_names,
    )
    assert metric_domain_kwargs["column"] == output_column_name
    if confirm_not_equal_column_name:
        assert metric_domain_kwargs["column"] != confirm_not_equal_column_name


@pytest.mark.unit
@pytest.mark.parametrize(
    [
        "input_column_name_a",
        "input_column_name_b",
        "output_column_name_a",
        "output_column_name_b",
    ],
    [
        pytest.param(
            "SHOULD_NOT_BE_QUOTED",
            sqlalchemy.quoted_name(value="should_be_quoted", quote=True),
            "SHOULD_NOT_BE_QUOTED",
            sqlalchemy.quoted_name(value="should_be_quoted", quote=True),
            id="column_a_does_not_need_to_be_quoted_column_b_must_remain_as_quoted",
        ),
        pytest.param(
            "SHOULD_NOT_BE_QUOTED",
            "should_be_quoted",
            "SHOULD_NOT_BE_QUOTED",
            sqlalchemy.quoted_name(value="should_be_quoted", quote=True),
            id="column_a_does_not_need_to_be_quoted_column_b_needs_to_be_quoted",
        ),
    ],
)
def test_get_dbms_compatible_metric_domain_column_pair_kwargs(
    sa,
    column_names_all_uppercase: list[str],
    input_column_name_a: str,
    input_column_name_b: str,
    output_column_name_a: Union[str, sqlalchemy.quoted_name],
    output_column_name_b: Union[str, sqlalchemy.quoted_name],
):
    not_quoted_column_name = "SHOULD_NOT_BE_QUOTED"
    quoted_column_name: sqlalchemy.quoted_name = sqlalchemy.quoted_name(
        value="should_be_quoted", quote=True
    )
    test_column_names: list[str] = column_names_all_uppercase + [
        not_quoted_column_name,
        quoted_column_name,
    ]

    metric_domain_kwargs: dict

    metric_domain_kwargs = get_dbms_compatible_metric_domain_kwargs(
        metric_domain_kwargs={
            "column_A": input_column_name_a,
            "column_B": input_column_name_b,
        },
        batch_columns_list=test_column_names,
    )
    assert metric_domain_kwargs["column_A"] == output_column_name_a
    assert metric_domain_kwargs["column_B"] == output_column_name_b


@pytest.mark.unit
@pytest.mark.unit
@pytest.mark.parametrize(
    [
        "input_column_list",
        "output_column_list",
    ],
    [
        pytest.param(
            [
                "SHOULD_NOT_BE_QUOTED",
                "should_be_quoted_0",
                "should_be_quoted_1",
                "should_be_quoted_2",
            ],
            [
                "SHOULD_NOT_BE_QUOTED",
                sqlalchemy.quoted_name(value="should_be_quoted_0", quote=True),
                sqlalchemy.quoted_name(value="should_be_quoted_1", quote=True),
                sqlalchemy.quoted_name(value="should_be_quoted_2", quote=True),
            ],
            id="column_list_has_three_columns_that_must_be_quoted",
        ),
    ],
)
def test_get_dbms_compatible_metric_domain_column_list_kwargs(
    sa,
    column_names_all_uppercase: list[str],
    input_column_list: list[str],
    output_column_list: list[Union[str, sqlalchemy.quoted_name]],
):
    not_quoted_column_name = "SHOULD_NOT_BE_QUOTED"
    quoted_column_name_0: sqlalchemy.quoted_name = sqlalchemy.quoted_name(
        value="should_be_quoted_0", quote=True
    )
    quoted_column_name_1: sqlalchemy.quoted_name = sqlalchemy.quoted_name(
        value="should_be_quoted_1", quote=True
    )
    quoted_column_name_2: sqlalchemy.quoted_name = sqlalchemy.quoted_name(
        value="should_be_quoted_2", quote=True
    )
    test_column_names: list[str] = column_names_all_uppercase + [
        not_quoted_column_name,
        quoted_column_name_0,
        quoted_column_name_1,
        quoted_column_name_2,
    ]
    """
    This shuffle intersperses input "column_list" so to ensure that there is no dependency on position of column names
    that must be quoted.  Sorting in assertion below ensures that types are correct, regardless of column order.
    """  # noqa: E501 # FIXME CoP
    random.shuffle(test_column_names)

    metric_domain_kwargs: dict

    metric_domain_kwargs = get_dbms_compatible_metric_domain_kwargs(
        metric_domain_kwargs={"column_list": input_column_list},
        batch_columns_list=test_column_names,
    )
    assert sorted(metric_domain_kwargs["column_list"]) == sorted(output_column_list)


_CASE_PARAMS: Final[list[str]] = [
    "mixedCase",
    "UPPERCASE",
    "lowercase",
    '"quotedMixedCase"',
    '"QUOTED_UPPERCASE"',
    '"quoted_lowercase"',
]


@pytest.mark.unit
@pytest.mark.parametrize("input_str", _CASE_PARAMS)
class TestCaseInsensitiveString:
    @pytest.mark.parametrize("other", _CASE_PARAMS)
    def test__eq__(
        self,
        input_str: str,
        other: str,
    ):
        other_case_insensitive = CaseInsensitiveString(other)
        input_case_insensitive = CaseInsensitiveString(input_str)

        # if either string is quoted, they must be exact match
        if input_case_insensitive.is_quoted() or other_case_insensitive.is_quoted():
            if input == other:
                assert input_case_insensitive == other
                assert input_case_insensitive == other_case_insensitive
            assert input_case_insensitive != CaseInsensitiveString(other.swapcase())
        elif input_str.lower() == other.lower():
            assert input_case_insensitive == other.swapcase()
            assert input_case_insensitive == CaseInsensitiveString(other.swapcase())
        else:
            assert input_case_insensitive != other_case_insensitive
            assert input_case_insensitive != other


@pytest.mark.unit
@pytest.mark.parametrize(
    "other", [None, 5, 1.5, object(), b"a"], ids=["none", "int", "float", "object", "bytes"]
)
def test_case_insensitive_string_is_not_equal_to_a_non_string(other: object) -> None:
    """Comparing with a non-string is a plain inequality on every supported Python.

    `NotImplemented` from the other operand's reflected `__eq__` must not be read as a truth
    value: through Python 3.13 that made the string equal to anything, and Python 3.14 raises.
    """
    name = CaseInsensitiveString("a")

    assert (name == other) is False
    assert name != other
    assert name not in [other]
    assert name in [other, "A"]


@pytest.mark.unit
def test_case_insensitive_string_is_equal_to_an_object_that_claims_equality_with_anything() -> None:
    assert CaseInsensitiveString("a") == mock.ANY
    assert CaseInsensitiveString('"a"') == mock.ANY


@pytest.mark.unit
def test_get_sqlalchemy_column_metadata_includes_primary_key_field(
    sql_data_connector_test_db_execution_engine,
):
    """Test that get_sqlalchemy_column_metadata includes primary_key field for all columns."""
    from great_expectations.execution_engine.sqlalchemy_batch_data import SqlAlchemyBatchData
    from great_expectations.expectations.metrics.util import get_sqlalchemy_column_metadata

    engine = sql_data_connector_test_db_execution_engine

    # Test table with single primary key
    batch_data = SqlAlchemyBatchData(execution_engine=engine, table_name="table_with_single_pk")
    engine.load_batch_data("__test_single_pk", batch_data)

    columns = get_sqlalchemy_column_metadata(
        execution_engine=engine,
        table_selectable=sqlalchemy.quoted_name("table_with_single_pk", quote=False),
        schema_name=None,
    )

    assert columns is not None
    assert len(columns) == 3  # id, name, value

    # All columns should have primary_key field
    assert all("primary_key" in col for col in columns)

    # Only 'id' should be marked as primary key
    pk_columns = [col["name"] for col in columns if col["primary_key"]]
    assert pk_columns == ["id"]

    # Other columns should not be primary keys
    non_pk_columns = [col["name"] for col in columns if not col["primary_key"]]
    assert set(non_pk_columns) == {"name", "value"}


@pytest.mark.unit
def test_get_sqlalchemy_column_metadata_composite_primary_key(
    sql_data_connector_test_db_execution_engine,
):
    """Test that composite primary keys are correctly identified."""
    from great_expectations.execution_engine.sqlalchemy_batch_data import SqlAlchemyBatchData
    from great_expectations.expectations.metrics.util import get_sqlalchemy_column_metadata

    engine = sql_data_connector_test_db_execution_engine

    batch_data = SqlAlchemyBatchData(execution_engine=engine, table_name="table_with_composite_pk")
    engine.load_batch_data("__test_composite_pk", batch_data)

    columns = get_sqlalchemy_column_metadata(
        execution_engine=engine,
        table_selectable=sqlalchemy.quoted_name("table_with_composite_pk", quote=False),
        schema_name=None,
    )

    assert columns is not None
    assert len(columns) == 4  # user_id, order_id, product, quantity

    # All columns should have primary_key field
    assert all("primary_key" in col for col in columns)

    # Both user_id and order_id should be marked as primary keys
    pk_columns = sorted([col["name"] for col in columns if col["primary_key"]])
    assert pk_columns == ["order_id", "user_id"]

    # Other columns should not be primary keys
    non_pk_columns = sorted([col["name"] for col in columns if not col["primary_key"]])
    assert non_pk_columns == ["product", "quantity"]


@pytest.mark.unit
def test_get_sqlalchemy_column_metadata_no_primary_key(
    sql_data_connector_test_db_execution_engine,
):
    """Test that tables without primary keys don't break."""
    from great_expectations.execution_engine.sqlalchemy_batch_data import SqlAlchemyBatchData
    from great_expectations.expectations.metrics.util import get_sqlalchemy_column_metadata

    engine = sql_data_connector_test_db_execution_engine

    batch_data = SqlAlchemyBatchData(execution_engine=engine, table_name="table_without_pk")
    engine.load_batch_data("__test_no_pk", batch_data)

    columns = get_sqlalchemy_column_metadata(
        execution_engine=engine,
        table_selectable=sqlalchemy.quoted_name("table_without_pk", quote=False),
        schema_name=None,
    )

    assert columns is not None
    assert len(columns) == 2  # description, amount

    # All columns should have primary_key field
    assert all("primary_key" in col for col in columns)

    # No columns should be marked as primary keys
    pk_columns = [col["name"] for col in columns if col["primary_key"]]
    assert pk_columns == []

    # All columns should have primary_key=False
    assert all(not col["primary_key"] for col in columns)


@pytest.mark.unit
def test_get_sqlalchemy_column_metadata_quoted_pk_column(
    sql_data_connector_test_db_execution_engine,
):
    """Test that quoted column names as primary keys work correctly."""
    from great_expectations.execution_engine.sqlalchemy_batch_data import SqlAlchemyBatchData
    from great_expectations.expectations.metrics.util import get_sqlalchemy_column_metadata

    engine = sql_data_connector_test_db_execution_engine

    batch_data = SqlAlchemyBatchData(execution_engine=engine, table_name="table_with_quoted_pk")
    engine.load_batch_data("__test_quoted_pk", batch_data)

    columns = get_sqlalchemy_column_metadata(
        execution_engine=engine,
        table_selectable=sqlalchemy.quoted_name("table_with_quoted_pk", quote=False),
        schema_name=None,
    )

    assert columns is not None
    assert len(columns) == 2  # UserId, UserName

    # All columns should have primary_key field
    assert all("primary_key" in col for col in columns)

    # UserId should be marked as primary key
    pk_columns = [col["name"] for col in columns if col["primary_key"]]
    assert len(pk_columns) == 1
    # Case-insensitive check
    assert pk_columns[0].lower() == "userid"


@pytest.mark.unit
@patch("great_expectations.expectations.metrics.util.sa")
def test_get_dialect_like_pattern_expression_is_resilient_to_missing_dialects(mock_sqlalchemy):
    # arrange
    # force the test to not depend on _anything_ in sqlalchemy.dialects
    mock_sqlalchemy.dialects = None
    column = create_autospec(sa.Column)

    class SomeSpecificDialect: ...

    class MockDialect(ModuleType):
        dialect = SomeSpecificDialect

    like_pattern = "foo"

    # act
    # expect this test to not raise an AttributeError
    expression = get_dialect_like_pattern_expression(
        column=column, dialect=MockDialect(name="mock dialect"), like_pattern=like_pattern
    )

    # assert
    assert expression is None


def _like_column() -> sa.Column:
    return sa.Column("col")


def _dialect_stub(dialect_attribute: str) -> ModuleType:
    """A dialect module carrying only the attribute the helper detects the dialect by."""
    dialect = ModuleType(f"stub_{dialect_attribute}")
    setattr(dialect, dialect_attribute, object)
    return dialect


def _compiled_like_expression(**kwargs: Any) -> str:
    """Render a LIKE expression against a real dialect so the SQL text can be asserted on."""
    expression = get_dialect_like_pattern_expression(
        column=_like_column(), dialect=sqlalchemy.dialects.postgresql, **kwargs
    )
    assert expression is not None
    return str(
        expression.compile(
            dialect=sqlalchemy.dialects.postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "positive,expected",
    [
        pytest.param(True, "col LIKE 'a!_b' ESCAPE '!'", id="positive"),
        pytest.param(False, "col NOT LIKE 'a!_b' ESCAPE '!'", id="negative"),
    ],
)
def test_get_dialect_like_pattern_expression_emits_escape_clause(positive: bool, expected: str):
    """An escape character must reach the SQL as an ESCAPE clause.

    Without it there is no way to match a literal '_' or '%', because both are wildcards.
    """
    assert _compiled_like_expression(like_pattern="a!_b", positive=positive, escape="!") == expected


@pytest.mark.unit
@pytest.mark.parametrize("positive", [True, False])
def test_get_dialect_like_pattern_expression_omits_escape_clause_by_default(positive: bool):
    """Callers that do not ask for an escape must get exactly the SQL they got before."""
    assert "ESCAPE" not in _compiled_like_expression(like_pattern="a_b", positive=positive)


# The supported dialects with no SQL ESCAPE clause on LIKE, by the attribute that selects
# each one's branch in get_dialect_like_pattern_expression. Both escape wildcards with a
# backslash inside the pattern instead: GoogleSQL
# (https://cloud.google.com/bigquery/docs/reference/standard-sql/operators#like_operator) and
# ClickHouse, whose server rejects `LIKE 'a!_c' ESCAPE '!'` as a syntax error even though its
# documentation describes the clause.
ESCAPE_UNSUPPORTING_DIALECTS = [
    pytest.param("BigQueryDialect", "BigQuery", id="bigquery"),
    pytest.param("ClickHouseDialect", "ClickHouse", id="clickhouse"),
]


@pytest.mark.unit
@pytest.mark.parametrize("dialect_attribute,dialect_name", ESCAPE_UNSUPPORTING_DIALECTS)
@pytest.mark.parametrize("positive", [True, False], ids=["positive", "negative"])
@pytest.mark.parametrize(
    "like_pattern,escape,expected_pattern",
    [
        pytest.param(
            r"a!_b!%c!!d\e", "!", r"a\_b\%c!d\\e", id="escaped-wildcards-escape-and-backslash"
        ),
        pytest.param("a_b%c", "!", "a_b%c", id="unescaped-wildcards-stay-wildcards"),
        pytest.param("a!bc", "!", "abc", id="escaped-ordinary-character"),
        pytest.param(r"a\_b\\c", "\\", r"a\_b\\c", id="backslash-as-escape"),
    ],
)
def test_get_dialect_like_pattern_expression_translates_escape_without_escape_clause(
    dialect_attribute: str,
    dialect_name: str,
    positive: bool,
    like_pattern: str,
    escape: str,
    expected_pattern: str,
):
    """A dialect with no ESCAPE clause must get the pattern rewritten to backslash escapes.

    Both escape '_', '%' and the backslash with a backslash inside the pattern, so the
    rewritten pattern matches the same rows the ESCAPE clause would elsewhere, and no clause
    is emitted for the database to reject.
    """
    expression = get_dialect_like_pattern_expression(
        column=_like_column(),
        dialect=_dialect_stub(dialect_attribute),
        like_pattern=like_pattern,
        positive=positive,
        escape=escape,
    )

    assert expression is not None
    assert expression.modifiers.get("escape") is None
    assert expression.right.value == expected_pattern


@pytest.mark.unit
@pytest.mark.parametrize("dialect_attribute,dialect_name", ESCAPE_UNSUPPORTING_DIALECTS)
def test_get_dialect_like_pattern_expression_rejects_unpaired_escape_without_escape_clause(
    dialect_attribute: str, dialect_name: str
):
    """A trailing escape with nothing to escape must fail before any SQL is sent."""
    with pytest.raises(ValueError, match=f"unpaired escape character '!'.*{dialect_name}"):
        get_dialect_like_pattern_expression(
            column=_like_column(),
            dialect=_dialect_stub(dialect_attribute),
            like_pattern="a_b!",
            escape="!",
        )


@pytest.mark.unit
@pytest.mark.parametrize("dialect_attribute,dialect_name", ESCAPE_UNSUPPORTING_DIALECTS)
def test_get_dialect_like_pattern_expression_allows_no_escape_without_escape_clause(
    dialect_attribute: str, dialect_name: str
):
    """The guard must only fire when an escape was actually requested."""
    expression = get_dialect_like_pattern_expression(
        column=_like_column(), dialect=_dialect_stub(dialect_attribute), like_pattern=r"a\_b"
    )

    assert expression is not None
    assert "ESCAPE" not in str(expression.compile(compile_kwargs={"literal_binds": True}))
    # Without an escape, the pattern reaches the database verbatim, backslashes and all.
    assert expression.right.value == r"a\_b"


# The dialects whose branch in get_dialect_like_pattern_expression is selected by a plain
# hasattr check, so a stub is enough to reach it. Teradata is left out because its branch
# tests issubclass against the real teradatasqlalchemy dialect, which is not installed here.
#
# Every one of these documents a SQL ESCAPE clause on LIKE: Trino
# (https://trino.io/docs/current/functions/comparison.html), Dremio
# (https://docs.dremio.com/cloud/reference/sql/sql-functions/functions/LIKE/) and Snowflake.
ESCAPE_SUPPORTING_DIALECT_ATTRIBUTES = [
    "TrinoDialect",
    "DremioDialect",
    "SnowflakeDialect",
]


@pytest.mark.unit
@pytest.mark.parametrize("dialect_attribute", ESCAPE_SUPPORTING_DIALECT_ATTRIBUTES)
@pytest.mark.parametrize("positive", [True, False], ids=["positive", "negative"])
def test_get_dialect_like_pattern_expression_emits_escape_for_supported_dialects(
    dialect_attribute: str, positive: bool
):
    """Every dialect the helper lets through must receive the ESCAPE clause it asked for.

    These three reach the same `column.like(..., escape=escape)` call as the dialects the
    integration suite covers, but none of them appears in any data-source list there --
    Dremio and Teradata have no test config at all, and Trino's is unused -- so this is
    why these tests pin ESCAPE support on the less-covered dialects.
    """
    expression = get_dialect_like_pattern_expression(
        column=_like_column(),
        dialect=_dialect_stub(dialect_attribute),
        like_pattern="a!_b",
        positive=positive,
        escape="!",
    )

    assert expression is not None
    compiled = str(expression.compile(compile_kwargs={"literal_binds": True}))
    assert compiled.endswith("LIKE 'a!_b' ESCAPE '!'")
    assert ("NOT LIKE" in compiled) is not positive


@pytest.mark.unit
@pytest.mark.parametrize(
    "dialect_name,select_statement_factory,expected_sql,mock_params,should_fail_substitution",
    [
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data).where(A.data == "test_value"),
            "SELECT a.id, a.data FROM a WHERE a.data = 'test_value'",
            {"data_1": "test_value"},
            False,
            id="string_param-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.data == "test_value"),
            "SELECT a.id, a.data FROM a WHERE a.data = 'test_value'",
            {"data_1": "test_value"},
            False,
            id="string_param-postgresql",
        ),
        pytest.param(
            "databricks",
            lambda: sa.select(A.id, A.data).where(A.data == "test_value"),
            "SELECT a.id, a.data FROM a WHERE a.data = 'test_value'",
            {"data_1": "test_value"},
            False,
            id="string_param-databricks",
        ),
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data).where(A.id == 42),
            "SELECT a.id, a.data FROM a WHERE a.id = 42",
            {"id_1": 42},
            False,
            id="int_param-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.id == 42),
            "SELECT a.id, a.data FROM a WHERE a.id = 42",
            {"id_1": 42},
            False,
            id="int_param-postgresql",
        ),
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data).where(A.id == 3.14),
            "SELECT a.id, a.data FROM a WHERE a.id = 3.14",
            {"id_1": 3.14},
            False,
            id="float_param-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.id == 3.14),
            "SELECT a.id, a.data FROM a WHERE a.id = 3.14",
            {"id_1": 3.14},
            False,
            id="float_param-postgresql",
        ),
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data).where(A.id.is_(True)),
            "SELECT a.id, a.data FROM a WHERE a.id = True",
            {"id_1": True},
            False,
            id="bool_param-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.id.is_(True)),
            "SELECT a.id, a.data FROM a WHERE a.id = True",
            {"id_1": True},
            False,
            id="bool_param-postgresql",
        ),
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data).where(A.data.is_(None)),
            "SELECT a.id, a.data FROM a WHERE a.data = None",
            {"data_1": None},
            False,
            id="none_param-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.data.is_(None)),
            "SELECT a.id, a.data FROM a WHERE a.data = None",
            {"data_1": None},
            False,
            id="none_param-postgresql",
        ),
        pytest.param(
            "databricks",
            lambda: sa.select(A.id, A.data).where(
                sa.or_(A.data == "value1", sa.and_(A.id > 10, A.data.like("%end%")))
            ),
            "SELECT a.id, a.data FROM a WHERE a.data = 'value1' "
            "OR (a.id > 10 AND a.data LIKE '%end%')",
            {"data_1": "value1", "id_1": 10, "data_2": "%end%"},
            False,
            id="multiple_params-databricks",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(
                sa.or_(A.data == "value1", sa.and_(A.id > 10, A.data.like("%end%")))
            ),
            "SELECT a.id, a.data FROM a WHERE a.data = 'value1' "
            "OR (a.id > 10 AND a.data LIKE '%end%')",
            {"data_1": "value1", "id_1": 10, "data_2": "%end%"},
            False,
            id="multiple_params-postgresql",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data).where(A.data.like("%test%")),
            "SELECT a.id, a.data FROM a WHERE a.data LIKE '%test%'",
            {"data_1": "%test%"},
            True,
            id="like_pattern-postgresql-fallback",
        ),
        pytest.param(
            "mysql",
            lambda: sa.select(A.id, A.data).where(A.data.like("%test%")),
            "SELECT a.id, a.data FROM a WHERE a.data LIKE '%test%'",
            {"data_1": "%test%"},
            True,
            id="like_pattern-mysql-fallback",
        ),
        pytest.param(
            "redshift",
            lambda: sa.select(A.id, A.data).where(A.data.like("%test%")),
            "SELECT a.id, a.data FROM a WHERE a.data LIKE '%test%'",
            {"data_1": "%test%"},
            True,
            id="like_pattern-redshift-fallback",
        ),
        pytest.param(
            "snowflake",
            lambda: sa.select(A.id, A.data).where(A.data.like("%test%")),
            "SELECT a.id, a.data FROM a WHERE a.data LIKE '%test%'",
            {"data_1": "%test%"},
            False,
            id="like_pattern-snowflake",
        ),
        pytest.param(
            "sqlite",
            lambda: sa.select(A.id, A.data),
            "SELECT a.id, a.data FROM a",
            {},
            False,
            id="no_params-sqlite",
        ),
        pytest.param(
            "postgresql",
            lambda: sa.select(A.id, A.data),
            "SELECT a.id, a.data FROM a",
            {},
            False,
            id="no_params-postgresql",
        ),
    ],
)
def test_sqlalchemy_select_to_sql_string_parameter_styles(
    dialect_name: str,
    select_statement_factory: Callable[[], sa.Select],
    expected_sql: str,
    mock_params: dict,
    should_fail_substitution: bool,
    mocker: MockerFixture,
) -> None:
    """
    Test sqlalchemy_select_to_sql_string with to verify
    different parameter styles work correctly.

    Args:
        should_fail_substitution: If True, the render_postcompile path will return
            unsubstituted placeholders, forcing fallback to literal_binds. This tests
            the dialect_name usage for %% unescaping.
    """
    # Arrange
    select_statement = select_statement_factory()

    # Track which compile call we're on
    compile_call_count = [0]

    def mock_compile(engine, compile_kwargs=None):
        """Mock compile that returns different results based on compile_kwargs."""
        compile_call_count[0] += 1

        mock_compiled = mocker.MagicMock()
        mock_compiled.params = mock_params

        if compile_kwargs and compile_kwargs.get("render_postcompile"):
            # First call with render_postcompile=True
            if should_fail_substitution and mock_params:
                # Return query with placeholder to force fallback
                placeholder_query = expected_sql
                for param_name, param_value in mock_params.items():
                    # Replace first param value with placeholder to trigger fallback
                    param_value_repr = repr(param_value)
                    if param_value_repr in placeholder_query:
                        placeholder_query = placeholder_query.replace(
                            param_value_repr, f":{param_name}", 1
                        )
                        break
                mock_compiled.__str__ = lambda self: placeholder_query
            else:
                # Successful render_postcompile - return fully substituted SQL
                mock_compiled.__str__ = lambda self: expected_sql
        # Second call with literal_binds=True (only happens on fallback)
        # For dialects that escape %, return with %% to test unescaping
        elif dialect_name in ("postgresql", "mysql", "redshift") and "%" in expected_sql:
            escaped_sql = expected_sql.replace("%", "%%")
            mock_compiled.__str__ = lambda self: escaped_sql
        else:
            mock_compiled.__str__ = lambda self: expected_sql

        return mock_compiled

    # Patch select_statement.compile
    with patch.object(select_statement, "compile", side_effect=mock_compile):
        # Create a mock engine with the specified dialect
        mock_engine = create_autospec(SqlAlchemyExecutionEngine)
        mock_engine.dialect_name = dialect_name

        # Create a mock dialect and engine
        mock_dialect = create_autospec(Dialect)
        mock_dialect.name = dialect_name
        mock_engine.dialect = mock_dialect

        mock_sqlalchemy_engine = create_autospec(Engine)
        mock_sqlalchemy_engine.dialect = mock_dialect
        mock_engine.engine = mock_sqlalchemy_engine

        # Act
        result = sqlalchemy_select_to_sql_string(mock_engine, select_statement)

        # Assert
        assert result == expected_sql + ";"

        # Verify compile call count based on whether fallback was expected
        if should_fail_substitution:
            assert compile_call_count[0] == 2, (
                f"Expected 2 compile calls (render_postcompile + literal_binds fallback) "
                f"but got {compile_call_count[0]}"
            )
        else:
            assert compile_call_count[0] == 1, (
                f"Expected 1 compile call (successful render_postcompile) "
                f"but got {compile_call_count[0]}"
            )


@pytest.mark.unit
@pytest.mark.parametrize(
    "schema_name,expected_table_ref",
    [
        pytest.param(
            "my_schema",
            "my_schema.my_table",
            id="with_schema_name",
        ),
        pytest.param(
            None,
            "my_table",
            id="without_schema_name",
        ),
    ],
)
def test_column_reflection_fallback_redshift_schema_qualified(
    schema_name: str | None,
    expected_table_ref: str,
    mocker: MockerFixture,
) -> None:
    """Test that column_reflection_fallback uses schema-qualified table names for Redshift.

    This tests the fix for the bug where fallback column detection would fail with
    'relation "my_table" does not exist' when tables are in a non-default schema.
    The fix ensures that when schema_name is provided, the fallback query uses
    schema-qualified table names (e.g., 'my_schema.my_table' instead of just 'my_table').
    """
    # Create a mock dialect that reports as Redshift
    mock_dialect = mocker.MagicMock()
    mock_dialect.name = "redshift"

    # Create mock connection and result
    mock_result = mocker.MagicMock()
    mock_result.keys.return_value = ["id", "name", "value"]
    mock_result.fetchone.return_value = (1, "test", 100)

    mock_connection = mocker.MagicMock()
    mock_connection.execute.return_value = mock_result
    mock_connection.__enter__ = mocker.MagicMock(return_value=mock_connection)
    mock_connection.__exit__ = mocker.MagicMock(return_value=False)

    mock_engine = mocker.MagicMock()
    mock_engine.engine = mocker.MagicMock()
    mock_engine.engine.connect.return_value = mock_connection

    # Track what gets passed to sa.text()
    text_calls = []
    original_text = sa.text

    def track_text(arg):
        text_calls.append(arg)
        return original_text(arg)

    mocker.patch.object(sa, "text", side_effect=track_text)

    # Call the function
    result = column_reflection_fallback(
        selectable="my_table",  # type: ignore[arg-type] # Exercise string-to-TextClause conversion.
        dialect=mock_dialect,
        sqlalchemy_engine=mock_engine,
        schema_name=schema_name,
    )

    # Verify the correct table reference was used
    assert expected_table_ref in text_calls, (
        f"Expected '{expected_table_ref}' in sa.text() calls, but got: {text_calls}"
    )
    assert isinstance(result, list)


class TestBuildColumnMetadataResultSQLServer:
    @staticmethod
    def _make_mock_engine(mocker: MockerFixture):
        mock_engine = mocker.MagicMock(spec=SqlAlchemyExecutionEngine)
        mock_dialect = mocker.MagicMock(spec=Dialect)
        mock_dialect.name = "mssql"
        mock_engine.dialect = mock_dialect
        return mock_engine

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "col_type,expected_str",
        [
            pytest.param("VARCHAR", "VARCHAR", id="string_from_fallback"),
            pytest.param("NVARCHAR", "NVARCHAR", id="string_nvarchar_from_fallback"),
            pytest.param("INTEGER", "INTEGER", id="string_integer_from_fallback"),
            pytest.param(sa.types.VARCHAR(), "VARCHAR", id="type_engine_varchar"),
            pytest.param(
                sa.types.VARCHAR(collation="SQL_Latin1_General_CP1_CI_AS"),
                "VARCHAR",
                id="type_engine_varchar_with_collation",
            ),
            pytest.param(sa.types.NVARCHAR(), "NVARCHAR", id="type_engine_nvarchar"),
            pytest.param(sa.types.INTEGER(), "INTEGER", id="type_engine_integer"),
        ],
    )
    def test_type_normalized_to_case_insensitive_string(
        self, mocker: MockerFixture, col_type, expected_str: str
    ):
        engine = self._make_mock_engine(mocker)
        result = _build_column_metadata_result([{"name": "col1", "type": col_type}], set(), engine)

        assert isinstance(result[0]["type"], CaseInsensitiveString)
        assert str(result[0]["type"]) == expected_str
        assert result[0]["type"] == expected_str.lower()


class _DialectDetectionStub:
    """A minimal stand-in for the ``dialect`` argument of
    ``get_dialect_regex_expression``, exposing only the attributes explicitly
    passed in.

    Unlike ``unittest.mock.Mock()``, which auto-creates every attribute on
    access, this object raises ``AttributeError`` for anything not set here.
    That distinction matters for this chain: several branches are detected
    with ``hasattr(dialect, "<Name>Dialect")``, so a ``Mock()`` would satisfy
    the *first* such branch (redshift) for every dialect under test, making
    every later ``hasattr`` branch permanently unreachable while the test
    still passed.
    """

    def __init__(self, **attrs: object) -> None:
        for name, value in attrs.items():
            setattr(self, name, value)


class _FakeSnowflakeDialect:
    """Stand-in for ``snowflake.sqlalchemy.snowdialect.SnowflakeDialect``.

    The real class lives in an optional vendor package. A fake is used here,
    together with patching the module-level ``snowflake`` name the helper
    reads, so the snowflake branch is exercised without that package
    installed.
    """


class _FakeTeradataDialect:
    """Stand-in for ``teradatasqlalchemy.dialect.TeradataDialect``, for the
    same reason as ``_FakeSnowflakeDialect`` above.
    """


class _FakeDatabricksDialect:
    """Stand-in for the databricks vendor package's ``DatabricksDialect``.

    The helper's databricks detection (``_is_databricks_dialect``)
    short-circuits to ``False`` whenever the module-level ``sqla_databricks``
    name is falsy, so that name must be patched to something truthy even
    though the branch itself is reached through ``hasattr``, not
    ``issubclass``.
    """


class _OracleSub(sa.dialects.oracle.dialect):  # type: ignore[misc,valid-type] # Dynamic dialect alias.
    """A concrete subclass of SQLAlchemy's bundled Oracle dialect.

    The chain detects Oracle with ``issubclass`` against the bundled
    dialect, the same idiom postgres, mysql, and sqlite use, because Oracle
    ships with SQLAlchemy. A subclass is used here for the same reason the
    postgres, mysql, and sqlite stubs are: it exercises the ``issubclass``
    relation rather than object identity, and so is strictly more permissive
    than what the execution engine passes, which is the bundled module.
    """


class _PGSub(sa.dialects.postgresql.dialect):  # type: ignore[misc,valid-type] # Dynamic dialect alias.
    pass


class _MySQLSub(sqlalchemy.dialects.mysql.base.MySQLDialect):
    pass


class _SQLiteSub(sa.dialects.sqlite.dialect):  # type: ignore[misc,valid-type] # Dynamic dialect alias.
    pass


class _SnowflakeSub(_FakeSnowflakeDialect):
    pass


class _TeradataSub(_FakeTeradataDialect):
    pass


# Attribute names the chain probes with `hasattr` directly on the top-level
# dialect object (as opposed to on `.dialect`). Used below to prove that no
# stub for one branch accidentally also satisfies another branch's
# detection.
_HASATTR_PROBED_DIALECT_NAMES: Final = (
    "DatabricksDialect",
    "RedshiftDialect",
    "BigQueryDialect",
    "TrinoDialect",
    "ClickHouseDialect",
    "DremioDialect",
)

# One entry per existing branch in `get_dialect_regex_expression`, in chain
# order: (case_id, dialect stub, module-level patches needed to reach it
# without installing an optional vendor package).
_REGEX_DIALECT_CASES: Final = {
    "postgresql": (
        _DialectDetectionStub(dialect=_PGSub),
        {},
    ),
    "databricks": (
        _DialectDetectionStub(DatabricksDialect=object()),
        {"sqla_databricks": SimpleNamespace(DatabricksDialect=_FakeDatabricksDialect)},
    ),
    "redshift": (
        _DialectDetectionStub(RedshiftDialect=object()),
        {},
    ),
    "mysql": (
        _DialectDetectionStub(dialect=_MySQLSub),
        {},
    ),
    "snowflake": (
        _DialectDetectionStub(dialect=_SnowflakeSub),
        {
            "snowflake": SimpleNamespace(
                sqlalchemy=SimpleNamespace(
                    snowdialect=SimpleNamespace(SnowflakeDialect=_FakeSnowflakeDialect)
                )
            )
        },
    ),
    "bigquery": (
        _DialectDetectionStub(BigQueryDialect=object()),
        {},
    ),
    "trino": (
        _DialectDetectionStub(TrinoDialect=object()),
        {},
    ),
    "clickhouse": (
        _DialectDetectionStub(ClickHouseDialect=object()),
        {},
    ),
    "dremio": (
        _DialectDetectionStub(DremioDialect=object()),
        {},
    ),
    "teradata": (
        _DialectDetectionStub(dialect=_TeradataSub),
        {
            "teradatasqlalchemy": SimpleNamespace(
                dialect=SimpleNamespace(TeradataDialect=_FakeTeradataDialect)
            )
        },
    ),
    "sqlite": (
        _DialectDetectionStub(dialect=_SQLiteSub),
        {},
    ),
}


def _render_regex_expression(case_id: str, positive: bool) -> str | None:
    stub: Any
    stub, patches = _REGEX_DIALECT_CASES[case_id]
    column: Any = sa.column("a")
    with contextlib.ExitStack() as stack:
        for name, value in patches.items():
            stack.enter_context(patch.object(metrics_util, name, value))
        # SQLColumnExpression alias doesn't expose .compile(); the runtime ColumnElement does
        expr: Any = get_dialect_regex_expression(
            column=column, regex="test", dialect=stub, positive=positive
        )
    if expr is None:
        return None
    return str(expr.compile(compile_kwargs={"literal_binds": True}))


@pytest.mark.unit
def test_get_dialect_regex_expression_stubs_are_mutually_exclusive() -> None:
    """Prove the eleven stubs above are pairwise non-overlapping, so a green
    result below reflects eleven distinct branches firing rather than one
    branch (e.g. the first `hasattr` branch, redshift) matching every case.

    Every stub is built from `_DialectDetectionStub`, which -- unlike
    `unittest.mock.Mock()` -- exposes exactly the attributes passed to it.
    This test checks that construction invariant mechanically: a `.dialect`
    stub exposes none of the names any `hasattr`-idiom branch probes, and a
    `hasattr`-idiom stub exposes exactly one such name (its own) and no
    `.dialect` attribute at all.
    """
    for case_id, (stub, _patches) in _REGEX_DIALECT_CASES.items():
        exposed_hasattr_names = [
            name for name in _HASATTR_PROBED_DIALECT_NAMES if hasattr(stub, name)
        ]
        if hasattr(stub, "dialect"):
            assert exposed_hasattr_names == [], (
                f"{case_id} stub uses the issubclass idiom but also exposes "
                f"hasattr-probed name(s) {exposed_hasattr_names}, which would let it "
                f"satisfy another branch's detection too"
            )
        else:
            assert len(exposed_hasattr_names) == 1, (
                f"{case_id} stub does not expose exactly one hasattr-probed name: "
                f"{exposed_hasattr_names}"
            )


@pytest.mark.unit
@pytest.mark.parametrize(
    "case_id,positive,expected_sql",
    [
        pytest.param("postgresql", True, "a ~ 'test'", id="postgresql-positive"),
        pytest.param("postgresql", False, "a !~ 'test'", id="postgresql-negative"),
        pytest.param("databricks", True, "regexp_like(a, 'test')", id="databricks-positive"),
        pytest.param("databricks", False, "NOT regexp_like(a, 'test')", id="databricks-negative"),
        pytest.param("redshift", True, "a ~ 'test'", id="redshift-positive"),
        pytest.param("redshift", False, "a !~ 'test'", id="redshift-negative"),
        pytest.param("mysql", True, "a REGEXP 'test'", id="mysql-positive"),
        pytest.param("mysql", False, "a NOT REGEXP 'test'", id="mysql-negative"),
        pytest.param("snowflake", True, "REGEXP_COUNT(a, 'test') > 0", id="snowflake-positive"),
        pytest.param("snowflake", False, "REGEXP_COUNT(a, 'test') = 0", id="snowflake-negative"),
        pytest.param("bigquery", True, "REGEXP_CONTAINS(a, 'test')", id="bigquery-positive"),
        pytest.param("bigquery", False, "NOT REGEXP_CONTAINS(a, 'test')", id="bigquery-negative"),
        pytest.param("trino", True, "regexp_like(a, 'test')", id="trino-positive"),
        pytest.param("trino", False, "NOT regexp_like(a, 'test')", id="trino-negative"),
        pytest.param("clickhouse", True, "match(a, 'test')", id="clickhouse-positive"),
        pytest.param("clickhouse", False, "NOT match(a, 'test')", id="clickhouse-negative"),
        pytest.param("dremio", True, "REGEXP_MATCHES(a, 'test')", id="dremio-positive"),
        pytest.param("dremio", False, "NOT REGEXP_MATCHES(a, 'test')", id="dremio-negative"),
        pytest.param(
            "teradata",
            True,
            "REGEXP_SIMILAR(a, 'test', 'i') = 1",
            id="teradata-positive",
        ),
        pytest.param(
            "teradata",
            False,
            "REGEXP_SIMILAR(a, 'test', 'i') = 0",
            id="teradata-negative",
        ),
        pytest.param("sqlite", True, "a <regexp> 'test'", id="sqlite-positive"),
        pytest.param("sqlite", False, "a <not regexp> 'test'", id="sqlite-negative"),
    ],
)
def test_get_dialect_regex_expression_pins_every_existing_branch(
    case_id: str, positive: bool, expected_sql: str
) -> None:
    """Pin the exact SQL `get_dialect_regex_expression` renders today for
    every one of the eleven existing dialect branches, in both the positive
    and negated form. This is a compile-only, database-free characterization
    test: no engine, connection, or optional vendor package is required.
    """
    rendered = _render_regex_expression(case_id, positive)

    assert rendered is not None, (
        f"{case_id} ({'positive' if positive else 'negative'}) unexpectedly returned None"
    )
    assert rendered == expected_sql


@pytest.mark.unit
@pytest.mark.parametrize(
    "positive,expected_sql",
    [
        pytest.param(True, "regexp_like(a, 'test')", id="positive"),
        # The negated form is `sa.not_()` applied to the positive one, so this
        # also pins how that wrapping renders -- which is what one aggregate
        # caller relies on, since it requests the positive form and negates in
        # Python rather than asking for the negated form.
        pytest.param(False, "NOT regexp_like(a, 'test')", id="negative"),
    ],
)
def test_get_dialect_regex_expression_renders_oracle_native_predicate(
    positive: bool, expected_sql: str
) -> None:
    """`get_dialect_regex_expression`'s branch chain now has an Oracle entry,
    detected the same `issubclass` way postgres, mysql, and sqlite already
    are, since Oracle ships with SQLAlchemy. It renders Oracle's native
    `REGEXP_LIKE` condition, in the same `sa.func.regexp_like(...)` /
    `sa.not_(...)` shape Trino and ClickHouse already use -- so the return
    value survives both direct use as a predicate and the one caller that
    wraps it in `sa.not_()` itself.
    """
    stub: Any = _DialectDetectionStub(dialect=_OracleSub)
    column: Any = sa.column("a")

    result: Any = get_dialect_regex_expression(
        column=column, regex="test", dialect=stub, positive=positive
    )

    assert result is not None
    rendered = str(result.compile(compile_kwargs={"literal_binds": True}))
    assert rendered == expected_sql


# `get_dialect_regex_expression` has 6 calling modules / 9 call sites, which reduce to four
# distinct *families* by call shape: the row-level condition family (a single call, one per
# polarity), the aggregate-value family (a single call plus a Python-side `sa.not_()` for the
# negative form), and the two list-form families (a call per regex in the list, combined with
# `sa.or_`/`sa.and_`). Of these, the curated suite exercises only `column_values.match_regex`,
# the positive half of the row-level family; the negative half is pinned above by
# `test_get_dialect_regex_expression_renders_oracle_native_predicate[negative]`.
# The three tests below reproduce the exact resolution shape of the remaining three families --
# they are not re-tests of the helper in isolation, they replicate what each family's own
# `_sqlalchemy` method does with the helper's return value -- and name the module each covers.


@pytest.mark.unit
def test_get_dialect_regex_expression_resolves_oracle_aggregate_family() -> None:
    """Covers the aggregate family:
    `great_expectations/expectations/metrics/column_aggregate_metrics/column_values_match_regex_values.py`
    and
    `great_expectations/expectations/metrics/column_aggregate_metrics/column_values_not_match_regex_values.py`.

    Both call `get_dialect_regex_expression(column, regex, _dialect)` once and use the result
    directly in a `sa.select(column).where(...)` query; the "not match" module additionally
    wraps the result in `sa.not_()` before using it as the `where()` predicate. This reproduces
    that exact resolution shape against an Oracle dialect and pins the resulting SQL, proving
    the branch is reached (a `None` return would raise `NotImplementedError` in production
    before a query is ever built).
    """
    stub: Any = _DialectDetectionStub(dialect=_OracleSub)
    column: Any = sa.column("a")

    regex_expression = get_dialect_regex_expression(column=column, regex="test", dialect=stub)
    assert regex_expression is not None, (
        "aggregate family: get_dialect_regex_expression returned None for Oracle -- "
        "column_values_match_regex_values.py and column_values_not_match_regex_values.py "
        "would raise NotImplementedError before building a query"
    )

    match_query = sa.select(column).where(regex_expression)
    assert str(match_query.compile(compile_kwargs={"literal_binds": True})) == (
        "SELECT a \nWHERE regexp_like(a, 'test')"
    )

    not_match_query = sa.select(column).where(sa.not_(regex_expression))
    assert str(not_match_query.compile(compile_kwargs={"literal_binds": True})) == (
        "SELECT a \nWHERE NOT regexp_like(a, 'test')"
    )


@pytest.mark.unit
def test_get_dialect_regex_expression_resolves_oracle_regex_list_match_family() -> None:
    """Covers the list-form match family:
    `great_expectations/expectations/metrics/column_map_metrics/column_values_match_regex_list.py`.

    That module calls `get_dialect_regex_expression` once per entry in `regex_list` and combines
    the results with `sa.or_()` (`match_on="any"`) or `sa.and_()` (`match_on="all"`). This
    reproduces that exact resolution shape against an Oracle dialect and pins both combined
    forms, proving the branch is reached for every call in the list -- not just the first.
    """
    stub: Any = _DialectDetectionStub(dialect=_OracleSub)
    column: Any = sa.column("a")
    regex_list = ["foo", "bar"]

    conditions: List[Any] = [
        get_dialect_regex_expression(column=column, regex=regex, dialect=stub)
        for regex in regex_list
    ]
    assert all(condition is not None for condition in conditions), (
        "regex_list match family: get_dialect_regex_expression returned None for Oracle on at "
        "least one entry -- column_values_match_regex_list.py would raise NotImplementedError "
        "before combining conditions"
    )

    any_condition = sa.or_(*conditions)
    assert str(any_condition.compile(compile_kwargs={"literal_binds": True})) == (
        "regexp_like(a, 'foo') OR regexp_like(a, 'bar')"
    )

    all_condition = sa.and_(*conditions)
    assert str(all_condition.compile(compile_kwargs={"literal_binds": True})) == (
        "regexp_like(a, 'foo') AND regexp_like(a, 'bar')"
    )


@pytest.mark.unit
def test_get_dialect_regex_expression_resolves_oracle_regex_list_not_match_family() -> None:
    """Covers the list-form not-match family:
    `great_expectations/expectations/metrics/column_map_metrics/column_values_not_match_regex_list.py`.

    That module calls `get_dialect_regex_expression(..., positive=False)` once per entry in
    `regex_list` and combines the results with `sa.and_()`. This reproduces that exact
    resolution shape against an Oracle dialect and pins the combined SQL, proving the negative
    branch is reached for every call in the list.
    """
    stub: Any = _DialectDetectionStub(dialect=_OracleSub)
    column: Any = sa.column("a")
    regex_list = ["foo", "bar"]

    conditions: List[Any] = [
        get_dialect_regex_expression(column=column, regex=regex, dialect=stub, positive=False)
        for regex in regex_list
    ]
    assert all(condition is not None for condition in conditions), (
        "regex_list not-match family: get_dialect_regex_expression returned None for Oracle on "
        "at least one entry -- column_values_not_match_regex_list.py would raise "
        "NotImplementedError before combining conditions"
    )

    compound_condition = sa.and_(*conditions)
    assert str(compound_condition.compile(compile_kwargs={"literal_binds": True})) == (
        "NOT regexp_like(a, 'foo') AND NOT regexp_like(a, 'bar')"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "positive,expected_sql,verbatim_sql",
    [
        pytest.param(
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?:test)(?s:.*)'",
            "a REGEXP_LIKE 'test'",
            id="positive",
        ),
        # Unlike Oracle, the negated form is its own operator token, not `sa.not_()` over
        # the positive one: the branch emits `NOT REGEXP_LIKE` the way the MySQL branch
        # emits `NOT REGEXP`. How `sa.not_()` over the positive form renders is pinned
        # separately below, because one aggregate caller relies on that instead.
        pytest.param(
            False,
            "a NOT REGEXP_LIKE '(*LF)(?s:.*)(?:test)(?s:.*)'",
            "a NOT REGEXP_LIKE 'test'",
            id="negative",
        ),
    ],
)
def test_get_dialect_regex_expression_renders_exasol_native_predicate(
    positive: bool, expected_sql: str, verbatim_sql: str
) -> None:
    """`get_dialect_regex_expression`'s chain has an Exasol entry, detected by the
    dialect instance's `name` rather than by `issubclass` or `hasattr`: the execution
    engine sets no dialect module for Exasol, so every caller hands the helper the
    live dialect instance (an `EXADialect_websocket`, whose `name` is `"exasol"`),
    and there is no Exasol class in core to test against. The stub carries only that
    attribute, which is exactly what the instance offers the chain.

    Exasol's `REGEXP_LIKE` is an infix predicate (`<expr> [NOT] REGEXP_LIKE
    <pattern>`); the function form is a parse error on the server. So the branch
    renders the MySQL `custom_op` shape with Exasol's operator tokens.

    The pattern is wrapped, not passed through: `REGEXP_LIKE` is a whole-string match on
    this dialect and the metric's contract is a substring search, so the branch emits
    `(*LF)(?s:.*)(?:<regex>)(?s:.*)`. **This test cannot prove that semantics.** The
    rendered text is byte-identical whichever way the server reads the predicate, so a
    compile-only assertion is blind to the difference -- which is precisely why the
    original branch shipped with the wrong reading and two green unit tests. What it can do
    is pin the literal and fail if the pattern is ever handed over verbatim again, which is
    what the `verbatim_sql` assertion below is for.

    A compile-only assertion is equally blind to whether the DOTALL modifier is *scoped*.
    A global `(?s)`, the scoped `(?s:...)` above, and no modifier at all each render as a
    valid quoted literal, so this test would stay green while the caller's own `.` silently
    changed meaning -- which is what a global `(?s)` does to it, and what the review comment
    on the branch caught. The same goes for `(*LF)`: dropping it renders fine and changes
    which line-break characters the caller's `.` will cross.

    Both semantics -- substring-versus-whole-string, and the newline behaviour -- are pinned
    by live-backend cases instead. For the newline behaviour, in
    `tests/integration/data_sources_and_expectations/expectations/test_expect_column_values_to_match_regex.py`:
    `test_exasol_caller_dot_does_not_cross_a_newline`, whose exact `unexpected_list`
    separates all three candidate wrappings, and
    `test_exasol_added_wildcards_still_cross_a_newline`, which fails if the modifier is
    deleted rather than scoped. For substring-versus-whole-string,
    `TestNormalSql::test_failure[exasol-empty_regex]` in
    `tests/integration/data_sources_and_expectations/expectations/test_expect_column_values_to_not_match_regex.py`,
    and `test_regex_match_is_a_substring_search_not_a_whole_string_match` in
    `tests/integration/data_sources_and_expectations/test_curated_backend_suite.py`. All
    are red against a live Exasol under the wrong wrapping and green under the right one.
    """
    stub: Any = _DialectDetectionStub(name="exasol")
    column: Any = sa.column("a")

    result: Any = get_dialect_regex_expression(
        column=column, regex="test", dialect=stub, positive=positive
    )

    assert result is not None
    rendered = str(result.compile(compile_kwargs={"literal_binds": True}))
    assert rendered == expected_sql
    assert rendered != verbatim_sql, (
        "the branch emitted the caller's pattern as the complete quoted literal, so it is "
        "asking the server for a whole-string match where the metric's contract is a "
        "substring search -- see the live-backend cases named in this test's docstring"
    )


@pytest.mark.unit
def test_get_dialect_regex_expression_resolves_exasol_aggregate_family() -> None:
    """Pins how `sa.not_()` renders over the Exasol branch's infix expression.

    The branch returns a `custom_op` binary expression, so `sa.not_()` over the positive
    form parenthesises the predicate -- `NOT (a REGEXP_LIKE 'test')` -- rather than
    switching to the `NOT REGEXP_LIKE` operator token that the row-level negative form
    uses and that the test above pins. That is a second rendering path through the same
    branch, so it is pinned separately. The shape below was executed verbatim against a
    live Exasol 2026.2.0-nano container and the server accepts it. Like the test above, it
    pins a rendering only -- the text does not reveal how the server reads the predicate.

    The two aggregate modules the Oracle test above names --
    `column_values_match_regex_values.py` and `column_values_not_match_regex_values.py` --
    reach the helper on Exasol, so the SQL pinned below is the SQL they emit. Each prefers
    `execution_engine.dialect_module` and falls back to `execution_engine.dialect` when it
    is None, which it is for Exasol; that fallback is what carries the live dialect instance
    into the branch this test drives directly.

    That makes the pinned SQL theirs. It does not make this test their coverage. It pins a
    rendering, and the rendering is blind to how the server reads the predicate. Whether
    those two modules compute the right answer on Exasol is settled by
    `tests/integration/metrics/column/test_values_match_regex_values.py` and its not-match
    twin, which run them against a live container -- `test_partial_match_characters[exasol]`
    in particular, whose expected rows separate a substring reading from a whole-string one.
    That the fallback resolves at all is pinned without a container by
    `test_module_less_exasol_dialect_reaches_the_regex_branch` in
    `tests/expectations/metrics/test_regex_unsupported_dialect.py`.
    """
    stub: Any = _DialectDetectionStub(name="exasol")
    column: Any = sa.column("a")

    regex_expression = get_dialect_regex_expression(column=column, regex="test", dialect=stub)
    assert regex_expression is not None, (
        "get_dialect_regex_expression returned None for Exasol -- the branch is gone or is "
        "no longer detected by dialect name, and the sa.not_() rendering below cannot be pinned"
    )

    match_query = sa.select(column).where(regex_expression)
    assert str(match_query.compile(compile_kwargs={"literal_binds": True})) == (
        "SELECT a \nWHERE a REGEXP_LIKE '(*LF)(?s:.*)(?:test)(?s:.*)'"
    )

    not_match_query = sa.select(column).where(sa.not_(regex_expression))
    assert str(not_match_query.compile(compile_kwargs={"literal_binds": True})) == (
        "SELECT a \nWHERE NOT (a REGEXP_LIKE '(*LF)(?s:.*)(?:test)(?s:.*)')"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "regex,positive,expected_sql",
    [
        pytest.param(
            "(?x) abc  # three letters",
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?x:(?x) abc  # three letters\n)(?s:.*)'",
            id="leading-verbose-flag-with-trailing-comment",
        ),
        pytest.param(
            "(?ix) a b c # letters",
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?x:(?ix) a b c # letters\n)(?s:.*)'",
            id="leading-verbose-and-ignorecase-flags-with-trailing-comment",
        ),
        pytest.param(
            "(?x) abc # comment",
            False,
            "a NOT REGEXP_LIKE '(*LF)(?s:.*)(?x:(?x) abc # comment\n)(?s:.*)'",
            id="negative-form-shares-the-terminated-literal",
        ),
        pytest.param(
            "(?x:a b)c",
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?:(?x:a b)c)(?s:.*)'",
            id="scoped-verbose-group-closes-itself",
        ),
        pytest.param(
            "a b",
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?:a b)(?s:.*)'",
            id="no-verbose-mode",
        ),
        pytest.param(
            "(",
            True,
            "a REGEXP_LIKE '(*LF)(?s:.*)(?:()(?s:.*)'",
            id="pattern-python-rejects",
        ),
    ],
)
def test_get_dialect_regex_expression_terminates_exasol_trailing_comment(
    regex: str, positive: bool, expected_sql: str
) -> None:
    """The wrapped literal must survive a comment the caller's own pattern leaves open.

    In verbose mode (`re.VERBOSE`, set by a leading `(?x)` or by `(?ix)` and friends) a `#`
    runs to the end of the pattern, so a caller's trailing comment would otherwise swallow
    the `)` that closes the wrapping's group and the trailing `(?s:.*)`, leaving the server
    an unbalanced pattern that it rejects. A newline ends the comment there and is ignorable
    whitespace in verbose mode.

    That group is `(?x:...)`, not `(?:...)`. A newline alone is not enough, because verbose
    mode can also arrive from a flag placed after the start of the pattern: Python 3.10
    applies such a flag to the whole pattern, while PCRE applies it forward from where it
    appears, so at the end of the caller's pattern extended mode would be off and the
    newline a literal character -- a match Python accepts and the server rejects. Wrapping
    the caller's pattern in `(?x:...)` puts the server in extended mode across all of it,
    which is what Python 3.10's global flag means.

    Only a pattern Python compiles with VERBOSE gets that group and newline. Outside verbose
    mode a newline is a literal character, so the literal must stay byte-for-byte the plain
    `(?:...)` form -- which is what the `a b`, scoped `(?x:a b)c` and uncompilable `(` cases
    pin, and what the parameterized rendering test above pins for a plain pattern.
    """
    stub: Any = _DialectDetectionStub(name="exasol")

    result: Any = get_dialect_regex_expression(
        column=sa.column("a"), regex=regex, dialect=stub, positive=positive
    )

    assert result is not None
    rendered = str(result.compile(compile_kwargs={"literal_binds": True}))
    assert rendered == expected_sql


@pytest.mark.unit
def test_get_dialect_regex_expression_keeps_verbose_mode_on_across_a_mid_pattern_flag() -> None:
    """A flag after the start of the caller's pattern must not make the newline a literal.

    Only Python 3.10 compiles `(?:(?x)a)b` at all, and it applies the flag to the whole
    pattern, so `re.search` matches `ab`. PCRE scopes the same flag to the group it sits in,
    which is why a verbose literal puts the caller's pattern in an outer `(?x:...)` group
    and not a plain `(?:...)`: there extended mode covers the appended newline wherever the
    caller's own flag appears. On 3.11+ the pattern does not compile, so it takes the
    unchanged path like any other rejected pattern.
    """
    regex = "(?:(?x)a)b"
    stub: Any = _DialectDetectionStub(name="exasol")

    result: Any = get_dialect_regex_expression(column=sa.column("a"), regex=regex, dialect=stub)

    assert result is not None
    rendered = str(result.compile(compile_kwargs={"literal_binds": True}))
    if sys.version_info >= (3, 11):
        assert rendered == "a REGEXP_LIKE '(*LF)(?s:.*)(?:(?:(?x)a)b)(?s:.*)'"
    else:
        assert rendered == "a REGEXP_LIKE '(*LF)(?s:.*)(?x:(?:(?x)a)b\n)(?s:.*)'"


@pytest.fixture
def sqlite_engine_with_two_loaded_batches(sa) -> SqlAlchemyExecutionEngine:
    """An execution engine holding two Batches' data, `second` loaded last.

    The datasource's cached execution engine is shared by every Batch it serves, so its
    "most recently loaded" Batch is whichever one any caller touched last.
    """
    from great_expectations.execution_engine.sqlalchemy_batch_data import SqlAlchemyBatchData

    engine = SqlAlchemyExecutionEngine(connection_string="sqlite://")
    with engine.get_connection() as connection:
        connection.execute(sa.text("CREATE TABLE first_table (x INTEGER)"))
        connection.execute(sa.text("CREATE TABLE second_table (x INTEGER)"))
    for batch_id, table_name in (("first", "first_table"), ("second", "second_table")):
        engine.load_batch_data(
            batch_id=batch_id,
            batch_data=SqlAlchemyBatchData(
                execution_engine=engine,
                selectable=sa.table(table_name),
                create_temp_table=False,
                source_table_name=table_name,
            ),
        )
    return engine


@pytest.mark.unit
def test_get_sqlalchemy_source_table_and_schema_returns_the_named_batch_table(
    sqlite_engine_with_two_loaded_batches: SqlAlchemyExecutionEngine,
):
    engine = sqlite_engine_with_two_loaded_batches
    assert engine.batch_manager.active_batch_data_id == "second"

    assert get_sqlalchemy_source_table_and_schema(engine, batch_id="first").name == "first_table"
    assert get_sqlalchemy_source_table_and_schema(engine, batch_id="second").name == "second_table"


@pytest.mark.unit
def test_get_sqlalchemy_source_table_and_schema_falls_back_to_the_last_loaded_batch(
    sqlite_engine_with_two_loaded_batches: SqlAlchemyExecutionEngine,
):
    engine = sqlite_engine_with_two_loaded_batches

    assert get_sqlalchemy_source_table_and_schema(engine).name == "second_table"
    assert get_sqlalchemy_source_table_and_schema(engine, batch_id="never_loaded").name == (
        "second_table"
    )


# Marked `postgresql`, not `unit`: recognising psycopg2 needs psycopg2 installed, which only the
# postgresql lane does. psycopg (3) is recognised from SQLAlchemy's dialect module alone.
@pytest.mark.postgresql
@pytest.mark.parametrize("driver", ["psycopg2", "psycopg"])
def test_attempt_allowing_relative_error_recognises_both_postgres_drivers(driver: str) -> None:
    """A driverless postgresql:// URL selects psycopg2 before SQLAlchemy 2.1 and psycopg after,
    so the approximate-quantile fallback has to accept either for that URL to behave the same."""
    dialect_module = importlib.import_module(f"sqlalchemy.dialects.postgresql.{driver}")

    assert metrics_util.attempt_allowing_relative_error(dialect_module.dialect())


@pytest.mark.unit
def test_attempt_allowing_relative_error_rejects_other_dialects() -> None:
    import sqlalchemy.dialects.sqlite

    assert not metrics_util.attempt_allowing_relative_error(sqlalchemy.dialects.sqlite.dialect())
