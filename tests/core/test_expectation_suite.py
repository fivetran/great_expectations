from __future__ import annotations

import uuid
from copy import copy, deepcopy
from typing import TYPE_CHECKING, Dict, Union
from unittest import mock
from unittest.mock import MagicMock, Mock  # noqa: TID251 # FIXME CoP
from uuid import UUID, uuid4

import pytest

import great_expectations as gx
import great_expectations.exceptions as gx_exceptions
import great_expectations.expectations as gxe
from great_expectations import __version__ as ge_version
from great_expectations import get_context
from great_expectations.compatibility.typing_extensions import override
from great_expectations.core.expectation_suite import ExpectationSuite
from great_expectations.core.serdes import _IdentifierBundle
from great_expectations.data_context import AbstractDataContext
from great_expectations.data_context.data_context.context_factory import set_context
from great_expectations.data_context.store.expectations_store import ExpectationsStore
from great_expectations.exceptions import InvalidExpectationConfigurationError
from great_expectations.expectations import (
    ExpectColumnValuesToBeUnique,
    ExpectColumnValuesToNotBeNull,
)
from great_expectations.expectations.expectation_configuration import (
    ExpectationConfiguration,
)
from great_expectations.expectations.row_conditions import (
    AndCondition,
    Column,
    ColumnComparisonCondition,
    ComparisonCondition,
    Operator,
    OrCondition,
)
from great_expectations.render import RenderedAtomicContent, RenderedAtomicValue

if TYPE_CHECKING:
    from great_expectations.expectations.expectation import Expectation


@pytest.fixture
def fake_expectation_suite_name() -> str:
    return "test_expectation_suite_name"


@pytest.fixture
def expect_column_values_to_be_in_set_col_a_with_meta() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_column_values_to_be_in_set",
        kwargs={
            "column": "a",
            "value_set": [1, 2, 3],
        },
        meta={"notes": "This is an expectation."},
    )


@pytest.fixture
def expect_column_values_to_be_in_set_col_a_with_meta_dict() -> dict:
    # Note, value_set is distinct to ensure this is treated as a different expectation
    return {
        "type": "expect_column_values_to_be_in_set",
        "kwargs": {
            "column": "a",
            "value_set": [1, 2, 3, 4, 5],
        },
        "meta": {"notes": "This is an expectation."},
    }


@pytest.fixture
def bad_expectation_dict() -> dict:
    return {
        "type": "expect_stuff_not_to_go_well",
        "kwargs": {},
        "meta": {"notes": "this_should_explode"},
    }


@pytest.fixture
def empty_suite_with_meta(fake_expectation_suite_name: str) -> ExpectationSuite:
    return ExpectationSuite(
        name=fake_expectation_suite_name,
        meta={"notes": "This is an expectation suite."},
    )


@pytest.fixture
def suite_with_single_expectation(
    expect_column_values_to_be_in_set_col_a_with_meta: ExpectationConfiguration,
    empty_suite_with_meta: ExpectationSuite,
) -> ExpectationSuite:
    empty_suite_with_meta.add_expectation_configuration(
        expect_column_values_to_be_in_set_col_a_with_meta
    )
    return empty_suite_with_meta


class TestInit:
    """Tests related to ExpectationSuite.__init__()"""

    @pytest.mark.unit
    def test_expectation_suite_init_defaults(
        self,
        empty_data_context: AbstractDataContext,
        fake_expectation_suite_name: str,
    ):
        suite = ExpectationSuite(name=fake_expectation_suite_name)

        default_meta = {"great_expectations_version": ge_version}

        assert suite.name == fake_expectation_suite_name
        assert suite.expectations == []
        assert suite.suite_parameters == {}
        assert suite.meta == default_meta
        assert suite.id is None

    @pytest.mark.unit
    def test_expectation_suite_init_overrides(
        self,
        empty_data_context: AbstractDataContext,
        fake_expectation_suite_name: str,
        expect_column_values_to_be_in_set_col_a_with_meta: ExpectationConfiguration,
    ):
        class DummyExecutionEngine:
            pass

        test_suite_parameters = {"$PARAMETER": "test_suite_parameters"}
        default_meta = {"great_expectations_version": ge_version}
        test_meta_base = {"test_key": "test_value"}
        test_meta = {**default_meta, **test_meta_base}
        test_id = "test_id"

        suite = ExpectationSuite(
            name=fake_expectation_suite_name,
            expectations=[expect_column_values_to_be_in_set_col_a_with_meta],
            suite_parameters=test_suite_parameters,
            meta=test_meta,
            id=test_id,
        )
        assert suite.name == fake_expectation_suite_name
        assert suite.expectation_configurations == [
            expect_column_values_to_be_in_set_col_a_with_meta
        ]
        assert suite.suite_parameters == test_suite_parameters
        assert suite.meta == test_meta
        assert suite.id == test_id

    @pytest.mark.unit
    def test_expectation_suite_init_overrides_expectations_dict_and_obj(
        self,
        empty_data_context: AbstractDataContext,
        fake_expectation_suite_name: str,
        expect_column_values_to_be_in_set_col_a_with_meta_dict: dict,
        expect_column_values_to_be_in_set_col_a_with_meta: ExpectationConfiguration,
    ):
        """What does this test and why?

        The expectations param of ExpectationSuite takes a list of ExpectationConfiguration or dicts and both can be provided at the same time. We need to make sure they both show up as expectation configurations in the instantiated ExpectationSuite.
        """  # noqa: E501 # FIXME CoP

        test_expectations_input: list[dict | ExpectationConfiguration] = [
            expect_column_values_to_be_in_set_col_a_with_meta_dict,
            expect_column_values_to_be_in_set_col_a_with_meta,
        ]

        suite = ExpectationSuite(
            name=fake_expectation_suite_name,
            expectations=test_expectations_input,
        )
        assert suite.name == fake_expectation_suite_name

        test_expected_expectations = [
            ExpectationConfiguration(**expect_column_values_to_be_in_set_col_a_with_meta_dict),
            expect_column_values_to_be_in_set_col_a_with_meta,
        ]
        assert len(suite.expectations) == 2
        assert suite.expectation_configurations == test_expected_expectations

    @pytest.mark.unit
    def test_bad_expectation_configs_are_skipped(
        self,
        bad_expectation_dict: dict,
        expect_column_values_to_be_in_set_col_a_with_meta_dict: dict,
    ):
        suite = ExpectationSuite(
            name="test_suite",
            expectations=[
                bad_expectation_dict,
                expect_column_values_to_be_in_set_col_a_with_meta_dict,
            ],
        )
        assert len(suite.expectations) == 1
        assert (
            suite.expectations[0].expectation_type
            == expect_column_values_to_be_in_set_col_a_with_meta_dict["type"]
        )

    @pytest.mark.unit
    def test_expectation_suite_init_overrides_non_json_serializable_meta(
        self,
        fake_expectation_suite_name: str,
    ):
        """What does this test and why?

        meta field overrides need to be json serializable, if not we raise an exception.
        """

        class NotSerializable:
            @override
            def __dict__(self):
                raise NotImplementedError

        test_meta = {"this_is_not_json_serializable": NotSerializable()}

        with pytest.raises(InvalidExpectationConfigurationError) as e:
            ExpectationSuite(
                name=fake_expectation_suite_name,
                meta=test_meta,
            )
        assert "is of type NotSerializable which cannot be serialized to json" in str(e.value)


class TestCRUDMethods:
    """Tests related to the 1.0 CRUD API."""

    expectation_suite_name = "test-suite"

    @pytest.fixture
    def expectation(self) -> gxe.ExpectColumnValuesToBeInSet:
        return gxe.ExpectColumnValuesToBeInSet(
            column="a",
            value_set=[1, 2, 3],
            result_format={"result_format": "BASIC"},
        )

    @pytest.mark.unit
    def test_instantiate_suite_with_expectations(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        columns = ["a", "b", "c", "d", "e"]
        expectations = [expectation.copy(update={"column": column}) for column in columns]
        suite = ExpectationSuite(name=self.expectation_suite_name, expectations=expectations)
        assert suite.expectations == expectations

    @pytest.mark.unit
    def test_instantiate_suite_fails_with_expectations_with_ids(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        columns = ["a", "b", "c", "d", "e"]
        expectations = [
            expectation.copy(update={"column": column, "id": uuid4()}) for column in columns
        ]
        with pytest.raises(
            ValueError,
            match=r"Expectations in parameter `expectations` must not belong to another ExpectationSuite.",  # noqa: E501 # FIXME CoP
        ):
            ExpectationSuite(name=self.expectation_suite_name, expectations=expectations)

    @pytest.mark.unit
    def test_add_success_with_saved_suite(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        suite = ExpectationSuite(name=self.expectation_suite_name)

        created_expectation = suite.add_expectation(expectation=expectation)

        assert created_expectation == context.expectations_store.add_expectation.return_value
        context.expectations_store.add_expectation.assert_called_once_with(
            suite=suite, expectation=expectation
        )

    @pytest.mark.unit
    def test_add_success_with_unsaved_suite(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = False
        set_context(project=context)
        suite = ExpectationSuite(name=self.expectation_suite_name)

        created_expectation = suite.add_expectation(expectation=expectation)

        assert created_expectation == expectation
        assert len(suite.expectations) == 1

        # expect that adding an expectation to this suite doesnt have the side effect of
        # persisting the suite to the data context
        context.expectations_store.set.assert_not_called()

    @pytest.mark.unit
    def test_add_doesnt_duplicate_when_expectation_already_exists(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        suite.add_expectation(expectation=expectation)

        assert len(suite.expectations) == 1
        context.expectations_store.update.assert_not_called()

    @pytest.mark.unit
    def test_add_doesnt_duplicate_when_expectation_differs_rendered_content(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        dup_expectation = deepcopy(expectation)
        dup_expectation.render()

        assert expectation.rendered_content != dup_expectation.rendered_content

        suite.add_expectation(expectation=dup_expectation)

        assert len(suite.expectations) == 1
        context.expectations_store.update.assert_not_called()

    @pytest.mark.unit
    def test_add_doesnt_duplicate_when_expectation_differs_meta(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        dup_expectation = deepcopy(expectation)
        dup_expectation.meta = {"author": "Guido van Rossum"}

        assert expectation.meta != dup_expectation.meta

        suite.add_expectation(expectation=dup_expectation)

        assert len(suite.expectations) == 1
        context.expectations_store.update.assert_not_called()

    @pytest.mark.unit
    def test_add_doesnt_duplicate_when_expectation_differs_notes(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        dup_expectation = deepcopy(expectation)
        dup_expectation.notes = "These are my notes!"

        assert expectation.notes != dup_expectation.notes

        suite.add_expectation(expectation=dup_expectation)

        assert len(suite.expectations) == 1
        context.expectations_store.update.assert_not_called()

    @pytest.mark.unit
    def test_add_doesnt_duplicate_when_expectation_differs_id(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )
        suite.expectations[0].id = str(uuid.uuid4())

        dup_expectation = deepcopy(expectation)
        dup_expectation.id = None

        assert expectation.id != dup_expectation.id

        suite.add_expectation(expectation=dup_expectation)

        assert len(suite.expectations) == 1
        context.expectations_store.update.assert_not_called()

    @pytest.mark.unit
    def test_add_returns_the_equivalent_expectation_already_in_the_suite(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        dup_expectation = deepcopy(expectation)
        dup_expectation.notes = "These are my notes!"

        returned_expectation = suite.add_expectation(expectation=dup_expectation)

        assert returned_expectation is suite.expectations[0]
        assert returned_expectation is not dup_expectation
        assert len(suite.expectations) == 1
        context.expectations_store.add_expectation.assert_not_called()

    @pytest.mark.filesystem
    def test_filesystem_saving_the_duplicate_that_was_passed_in_points_to_the_returned_one(
        self, empty_data_context, expectation
    ):
        suite = empty_data_context.suites.add(ExpectationSuite("test-suite"))
        duplicate = deepcopy(expectation)
        suite.add_expectation(expectation)
        suite.add_expectation(duplicate)

        with pytest.raises(RuntimeError, match="the Expectation that add_expectation returned"):
            duplicate.save()

    @pytest.mark.filesystem
    def test_filesystem_expectation_returned_for_a_duplicate_can_be_saved(
        self, empty_data_context, expectation
    ):
        context = empty_data_context
        suite_name = "test-suite"
        suite = context.suites.add(ExpectationSuite(suite_name))
        original_expectation = suite.add_expectation(expectation)

        returned_expectation = suite.add_expectation(
            deepcopy(expectation).copy(update={"id": None})
        )
        assert returned_expectation is original_expectation
        updated_column_name = "foo"
        returned_expectation.column = updated_column_name
        returned_expectation.save()

        suite = context.suites.get(suite_name)
        assert len(suite.expectations) == 1
        assert suite.expectations[0].column == updated_column_name

    @pytest.mark.unit
    def test_add_doesnt_mutate_suite_when_save_fails(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.add_expectation.side_effect = (
            ConnectionError()
        )  # arbitrary exception
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name="test-suite",
        )

        with pytest.raises(ConnectionError):  # exception type isn't important
            suite.add_expectation(expectation=expectation)

        assert len(suite.expectations) == 0, "Expectation must not be added to Suite."

    @pytest.mark.unit
    def test_add_success_when_attributes_are_identical(self):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)

        parameters = {"column": "passenger_count"}
        expectation_a = ExpectColumnValuesToBeUnique(**parameters)
        expectation_b = ExpectColumnValuesToNotBeNull(**parameters)

        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation_a],
        )

        suite.add_expectation(expectation=expectation_b)

        assert len(suite.expectations) == 2

    @pytest.mark.unit
    def test_delete_success_with_saved_suite(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        context.expectations_store.has_key.return_value = True
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        deleted_expectation = suite.delete_expectation(expectation=expectation)

        assert deleted_expectation == expectation
        assert suite.expectations == []

        # expect that the data context is kept in sync with the mutation
        context.expectations_store.delete_expectation.assert_called_once_with(
            suite=suite, expectation=expectation
        )

    @pytest.mark.unit
    def test_delete_success_with_unsaved_suite(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        context.expectations_store.has_key.return_value = False
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
            expectations=[expectation],
        )

        deleted_expectation = suite.delete_expectation(expectation=expectation)

        assert deleted_expectation == expectation
        assert suite.expectations == []
        # expect that deleting an expectation from this suite doesnt have the side effect of
        # persisting the suite to the data context
        context.expectations_store.delete_expectation.assert_not_called()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "input_kwargs",
        [
            pytest.param({"id": str(uuid.uuid4())}, id="id"),
            pytest.param({"meta": {"author": "Alexandre Dumas"}}, id="meta"),
            pytest.param({"notes": "Just some thoughts!"}, id="notes"),
        ],
    )
    def test_delete_success_with_equalish_expectation(self, input_kwargs: dict):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)

        expectation = gxe.ExpectColumnValuesToBeInSet(column="a", value_set=[1, 2, 3])
        suite = ExpectationSuite(
            name="test-suite",
            expectations=[expectation],
        )

        suite.delete_expectation(
            expectation=gxe.ExpectColumnValuesToBeInSet(
                column="a", value_set=[1, 2, 3], **input_kwargs
            )
        )
        assert suite.expectations == []

    @pytest.mark.unit
    def test_delete_fails_when_expectation_is_not_found(self, expectation):
        context = Mock(spec=AbstractDataContext)
        set_context(project=context)
        suite = ExpectationSuite(
            name="test-suite",
        )

        with pytest.raises(KeyError, match=r"No matching expectation was found."):
            suite.delete_expectation(expectation=expectation)

        context.expectations_store.delete_expectation.assert_not_called()

    @pytest.mark.unit
    def test_delete_doesnt_mutate_suite_when_save_fails(self, expectation):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        context.expectations_store.delete_expectation.side_effect = (
            ConnectionError()
        )  # arbitrary exception
        set_context(project=context)
        suite = ExpectationSuite(
            name="test-suite",
            expectations=[expectation],
        )

        with pytest.raises(ConnectionError):  # exception type isn't important
            suite.delete_expectation(expectation=expectation)

        assert len(suite.expectations) == 1, "Expectation must still be in Suite."

    @pytest.mark.unit
    def test_delete_restores_original_expectations_when_save_fails(self):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        context.expectations_store.delete_expectation.side_effect = KeyError()
        set_context(project=context)
        saved_expectation = gxe.ExpectColumnValuesToBeInSet(column="a", value_set=[1, 2, 3])
        other_expectation = gxe.ExpectColumnValuesToBeUnique(column="b")
        suite = ExpectationSuite(
            name="test-suite",
            expectations=[saved_expectation, other_expectation],
        )
        # the store assigns ids when a suite is saved; mimic that here
        saved_expectation.id = str(uuid.uuid4())
        other_expectation.id = str(uuid.uuid4())
        equivalent_expectation = gxe.ExpectColumnValuesToBeInSet(column="a", value_set=[1, 2, 3])

        with pytest.raises(KeyError):
            suite.delete_expectation(expectation=equivalent_expectation)

        # the suite must be unchanged: same objects, same order, ids intact
        assert suite.expectations == [saved_expectation, other_expectation]
        assert all(exp.id for exp in suite.expectations)

    @pytest.mark.unit
    def test_delete_passes_the_suites_own_expectation_to_the_store(self):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        saved_expectation = gxe.ExpectColumnValuesToBeInSet(column="a", value_set=[1, 2, 3])
        suite = ExpectationSuite(name="test-suite", expectations=[saved_expectation])
        saved_expectation.id = str(uuid.uuid4())  # the store assigns ids when a suite is saved

        # an equivalent Expectation that has no id, i.e. it was never added to the suite
        suite.delete_expectation(
            expectation=gxe.ExpectColumnValuesToBeInSet(column="a", value_set=[1, 2, 3])
        )

        assert suite.expectations == []
        context.expectations_store.delete_expectation.assert_called_once_with(
            suite=suite, expectation=saved_expectation
        )

    @pytest.mark.unit
    def test_save_success(self):
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = True
        set_context(project=context)
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
        )
        store_key = context.expectations_store.get_key.return_value

        suite.save()

        # expect that the data context is kept in sync
        context.expectations_store.update.assert_called_once_with(key=store_key, value=suite)

    @pytest.mark.unit
    def test_save_before_add_raises(self):
        gx.get_context(mode="ephemeral")
        suite = ExpectationSuite(
            name=self.expectation_suite_name,
        )

        with pytest.raises(gx_exceptions.ExpectationSuiteNotAddedError):
            suite.save()

    @pytest.mark.filesystem
    def test_filesystem_context_update_suite_adds_ids(self, empty_data_context, expectation):
        context = empty_data_context
        self._test_update_suite_adds_ids(context, expectation)

    def _test_update_suite_adds_ids(self, context, expectation):
        suite_name = "test-suite"
        suite = ExpectationSuite(suite_name)
        suite = context.suites.add(suite)
        uuid_to_test = suite.id
        try:
            UUID(uuid_to_test)
        except TypeError:
            pytest.fail(f"Expected UUID in ExpectationSuite.id, found {uuid_to_test}")
        expectation.id = None
        suite.add_expectation(expectation)
        expectation = copy(expectation)
        expectation.column = "foo"
        suite.add_expectation(expectation)
        assert len(suite.expectations) == 2
        for expectation in suite.expectations:
            uuid_to_test = expectation.id
            try:
                UUID(uuid_to_test)
            except TypeError:
                pytest.fail(f"Expected UUID in ExpectationConfiguration.id, found {uuid_to_test}")

    @pytest.mark.unit
    def test_suite_add_expectation_doesnt_allow_adding_an_expectation_with_id(self, expectation):
        suite = ExpectationSuite("test-suite")
        provided_id = "6b3f003d-d97b-4649-ba23-3f4e30986297"
        expectation.id = provided_id

        with pytest.raises(
            RuntimeError,
            match=r"Cannot add Expectation because it already belongs to an ExpectationSuite.",
        ):
            suite.add_expectation(expectation)

    @pytest.mark.filesystem
    def test_filesystem_expectation_can_be_saved_after_added(self, empty_data_context, expectation):
        context = empty_data_context
        self._test_expectation_can_be_saved_after_added(context, expectation)

    def _test_expectation_can_be_saved_after_added(self, context, expectation):
        suite_name = "test-suite"
        suite = ExpectationSuite(suite_name)
        suite = context.suites.add(suite)
        suite.add_expectation(expectation)
        updated_column_name = "foo"
        assert expectation.column != updated_column_name
        expectation.column = updated_column_name
        expectation.save()
        assert suite.expectations[0].column == updated_column_name
        suite = context.suites.get(suite_name)
        assert len(suite.expectations) == 1
        assert suite.expectations[0].column == updated_column_name

    @pytest.mark.filesystem
    def test_filesystem_expectation_can_be_saved_after_update(
        self, empty_data_context, expectation
    ):
        context = empty_data_context
        self._test_expectation_can_be_saved_after_update(context, expectation)

    def _test_expectation_can_be_saved_after_update(self, context, expectation):
        suite_name = "test-suite"
        suite = ExpectationSuite(suite_name, expectations=[expectation])
        suite = context.suites.add(suite)
        expectation = suite.expectations[0]
        updated_column_name = "foo"
        expectation.column = updated_column_name
        expectation.save()
        assert suite.expectations[0].column == updated_column_name
        suite = context.suites.get(suite_name)
        assert len(suite.expectations) == 1
        assert suite.expectations[0].column == updated_column_name

    @pytest.mark.filesystem
    def test_expectation_save_only_persists_single_change(self, empty_data_context):
        context = empty_data_context
        suite_name = "test-suite"
        expectations = [
            gxe.ExpectColumnValuesToBeInSet(
                column="a",
                value_set=[1, 2, 3],
            ),
            gxe.ExpectColumnValuesToBeInSet(
                column="b",
                value_set=[4, 5, 6],
            ),
        ]

        suite = ExpectationSuite(
            name=suite_name,
            expectations=expectations,
        )
        context.suites.add(suite)

        assert suite.expectations[0].column == "a"
        assert suite.expectations[1].column == "b"

        # Change the column names of both expectations
        expectation = suite.expectations[0]
        other_expectation = suite.expectations[1]
        expectation.column = "c"
        other_expectation.column = "d"

        # Only persist change made to first expectation
        expectation.save()

        updated_suite = context.suites.get(name=suite_name)

        assert updated_suite.expectations[0].column == "c"
        assert updated_suite.expectations[1].column == "b"

    @pytest.mark.unit
    def test_expectation_suite_name_can_be_updated(self):
        """Expect that ExpectationSuite.name can be updated directly"""
        suite = ExpectationSuite(name=self.expectation_suite_name)
        new_name = "updated name"
        suite.name = "updated name"
        assert suite.name == new_name


COLUMN_COMPARISON_OPERATORS = [
    Operator.EQUAL,
    Operator.NOT_EQUAL,
    Operator.LESS_THAN,
    Operator.LESS_THAN_OR_EQUAL,
    Operator.GREATER_THAN,
    Operator.GREATER_THAN_OR_EQUAL,
]


@pytest.mark.unit
class TestAddExpectationDeduplicatesByColumnComparison:
    """Two Expectations are one only if their column comparisons are the same too."""

    @pytest.fixture
    def suite(self) -> ExpectationSuite:
        context = Mock(spec=AbstractDataContext)
        context.expectations_store.has_key.return_value = False
        set_context(project=context)
        return ExpectationSuite(name="test-suite")

    @staticmethod
    def _not_null(row_condition) -> ExpectColumnValuesToNotBeNull:
        return ExpectColumnValuesToNotBeNull(column="x", row_condition=row_condition)

    @staticmethod
    def _column_comparison(
        left: str = "end_date",
        operator: Operator = Operator.GREATER_THAN,
        right: str = "start_date",
    ) -> ColumnComparisonCondition:
        return ColumnComparisonCondition(
            column=Column(left), operator=operator, other_column=Column(right)
        )

    def test_identical_column_comparisons_collapse_to_one_expectation(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison()))
        suite.add_expectation(self._not_null(self._column_comparison()))

        assert len(suite.expectations) == 1

    def test_swapping_the_two_columns_makes_a_distinct_expectation(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison("a", Operator.LESS_THAN, "b")))
        suite.add_expectation(self._not_null(self._column_comparison("b", Operator.LESS_THAN, "a")))

        assert len(suite.expectations) == 2

    def test_changing_only_the_other_column_makes_a_distinct_expectation(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison("a", Operator.EQUAL, "b")))
        suite.add_expectation(self._not_null(self._column_comparison("a", Operator.EQUAL, "c")))

        assert len(suite.expectations) == 2

    @pytest.mark.parametrize("index", range(len(COLUMN_COMPARISON_OPERATORS)))
    def test_changing_only_the_operator_makes_a_distinct_expectation(self, suite, index: int):
        first = COLUMN_COMPARISON_OPERATORS[index]
        second = COLUMN_COMPARISON_OPERATORS[(index + 1) % len(COLUMN_COMPARISON_OPERATORS)]
        suite.add_expectation(self._not_null(self._column_comparison("a", first, "b")))
        suite.add_expectation(self._not_null(self._column_comparison("a", second, "b")))

        assert len(suite.expectations) == 2

    def test_a_column_comparison_and_a_literal_comparison_are_distinct_expectations(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison("a", Operator.EQUAL, "b")))
        suite.add_expectation(
            self._not_null(
                ComparisonCondition(column=Column("a"), operator=Operator.EQUAL, parameter="b")
            )
        )

        assert len(suite.expectations) == 2

    def test_a_column_comparison_and_no_row_condition_are_distinct_expectations(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison()))
        suite.add_expectation(self._not_null(None))

        assert len(suite.expectations) == 2

    @pytest.mark.parametrize("group", [AndCondition, OrCondition])
    def test_column_comparisons_inside_a_group_are_told_apart(self, suite, group):
        literal = ComparisonCondition(
            column=Column("status"), operator=Operator.EQUAL, parameter="shipped"
        )
        suite.add_expectation(
            self._not_null(
                group(conditions=[literal, self._column_comparison("a", Operator.LESS_THAN, "b")])
            )
        )
        suite.add_expectation(
            self._not_null(
                group(conditions=[literal, self._column_comparison("b", Operator.LESS_THAN, "a")])
            )
        )
        suite.add_expectation(
            self._not_null(
                group(conditions=[literal, self._column_comparison("a", Operator.LESS_THAN, "b")])
            )
        )

        assert len(suite.expectations) == 2

    def test_a_different_expectation_with_the_same_column_comparison_stays_distinct(self, suite):
        suite.add_expectation(self._not_null(self._column_comparison()))
        suite.add_expectation(
            ExpectColumnValuesToBeUnique(column="x", row_condition=self._column_comparison())
        )

        assert len(suite.expectations) == 2


class TestSuiteParameterOptions:
    """Tests around the suite_parameter_options property of ExpectationSuites.

    Note: suite_parameter_options is currently a sorted tuple, but doesn't necessarily have to be
    """

    SUITE_PARAMETER_VALUE_SET = "my_value_set"
    SUITE_PARAMETER_MIN = "my_min"
    SUITE_PARAMETER_MAX = "my_max"

    @pytest.fixture
    def expectation_suite(self) -> ExpectationSuite:
        get_context(mode="ephemeral")
        return ExpectationSuite("test-suite")

    @pytest.fixture
    def expectation_with_suite_parameter(
        self,
    ) -> Expectation:
        return gxe.ExpectColumnDistinctValuesToBeInSet(
            column="a", value_set={"$PARAMETER": self.SUITE_PARAMETER_VALUE_SET}
        )

    @pytest.fixture
    def expectation_with_duplicate_suite_parameter(
        self,
    ) -> Expectation:
        return gxe.ExpectColumnDistinctValuesToContainSet(
            column="a", value_set={"$PARAMETER": self.SUITE_PARAMETER_VALUE_SET}
        )

    @pytest.fixture
    def expectation_with_multiple_suite_parameters(
        self,
    ) -> Expectation:
        return gxe.ExpectColumnValuesToBeBetween(
            column="c",
            min_value={"$PARAMETER": self.SUITE_PARAMETER_MIN},
            max_value={"$PARAMETER": self.SUITE_PARAMETER_MAX},
        )

    @pytest.fixture
    def expectation_without_suite_parameters(
        self,
    ) -> Expectation:
        return gxe.ExpectColumnDistinctValuesToBeInSet(column="d", value_set=[1, 2])

    @pytest.mark.unit
    def test_empty_suite(self, expectation_suite: ExpectationSuite):
        assert expectation_suite.suite_parameter_options == tuple()

    @pytest.mark.unit
    def test_expectations_but_no_evaluation_params(
        self,
        expectation_suite: ExpectationSuite,
        expectation_without_suite_parameters: Expectation,
    ):
        expectation_suite.add_expectation(expectation_without_suite_parameters)

        assert expectation_suite.suite_parameter_options == tuple()

    @pytest.mark.unit
    def test_expectation_with_suite_parameter(
        self,
        expectation_suite: ExpectationSuite,
        expectation_with_suite_parameter: Expectation,
    ):
        expectation_suite.add_expectation(expectation_with_suite_parameter)

        assert expectation_suite.suite_parameter_options == (self.SUITE_PARAMETER_VALUE_SET,)

    @pytest.mark.unit
    def test_duplicate_suite_parameters_only_show_once(
        self,
        expectation_suite: ExpectationSuite,
        expectation_with_suite_parameter: Expectation,
        expectation_with_duplicate_suite_parameter: Expectation,
    ):
        expectation_suite.add_expectation(expectation_with_suite_parameter)
        expectation_suite.add_expectation(expectation_with_duplicate_suite_parameter)

        assert expectation_suite.suite_parameter_options == (self.SUITE_PARAMETER_VALUE_SET,)

    @pytest.mark.unit
    def test_multiple_suite_parameters_on_one_expectation(
        self,
        expectation_suite: ExpectationSuite,
        expectation_with_multiple_suite_parameters: Expectation,
    ):
        expectation_suite.add_expectation(expectation_with_multiple_suite_parameters)

        assert expectation_suite.suite_parameter_options == (
            self.SUITE_PARAMETER_MAX,
            self.SUITE_PARAMETER_MIN,
        )

    @pytest.mark.unit
    def test_multiple_suite_parameters_across_multiple_expectation(
        self,
        expectation_suite: ExpectationSuite,
        expectation_with_suite_parameter: Expectation,
        expectation_with_multiple_suite_parameters: Expectation,
    ):
        expectation_suite.add_expectation(expectation_with_suite_parameter)
        expectation_suite.add_expectation(expectation_with_multiple_suite_parameters)

        assert expectation_suite.suite_parameter_options == (
            self.SUITE_PARAMETER_MAX,
            self.SUITE_PARAMETER_MIN,
            self.SUITE_PARAMETER_VALUE_SET,
        )


class TestEqDunder:
    @pytest.mark.unit
    def test_equality_to_unsupported_class_is_false(
        self, suite_with_single_expectation: ExpectationSuite
    ):
        """If we are not comparing to an ExpectationSuite or dict then we should return False."""

        class UnsupportedClass:
            pass

        return_value = suite_with_single_expectation == UnsupportedClass()
        assert not return_value

    @pytest.mark.unit
    def test_expectation_suite_equality_single_expectation_true(
        self, suite_with_single_expectation: ExpectationSuite
    ):
        different_but_equivalent_suite = deepcopy(suite_with_single_expectation)
        assert suite_with_single_expectation == different_but_equivalent_suite
        assert different_but_equivalent_suite == suite_with_single_expectation

        assert not suite_with_single_expectation != different_but_equivalent_suite
        assert not different_but_equivalent_suite != suite_with_single_expectation

    @pytest.mark.parametrize(
        "attribute,new_value",
        [
            pytest.param("name", "different_name"),
            pytest.param(
                "data_context",
                MagicMock(),
                marks=pytest.mark.xfail(
                    strict=True,
                    raises=AssertionError,
                    reason="Currently data_context is not considered in ExpectationSuite equality",
                ),
            ),
            pytest.param("expectations", []),
            pytest.param("suite_parameters", {"different": "suite_parameters"}),
            pytest.param("meta", {"notes": "Different meta."}),
            pytest.param(
                "id",
                "different_id",
                marks=pytest.mark.xfail(
                    strict=True,
                    raises=AssertionError,
                    reason="Currently id is not considered in ExpectationSuite equality",
                ),
            ),
        ],
    )
    @pytest.mark.unit
    def test_expectation_suite_equality_false(
        self,
        attribute: str,
        new_value: Union[str, Dict[str, str]],
        suite_with_single_expectation: ExpectationSuite,
    ):
        different_but_equivalent_suite = deepcopy(suite_with_single_expectation)

        setattr(different_but_equivalent_suite, attribute, new_value)

        assert suite_with_single_expectation != different_but_equivalent_suite
        assert different_but_equivalent_suite != suite_with_single_expectation
        assert suite_with_single_expectation != different_but_equivalent_suite
        assert different_but_equivalent_suite != suite_with_single_expectation


class TestExpectationsAreEqualish:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        "expectation_a,expectation_b",
        [
            pytest.param(
                gxe.ExpectColumnValuesToBeInSet(
                    column="a",
                    value_set=[1, 2, 3],
                    result_format={"result_format": "BASIC"},
                ),
                gxe.ExpectColumnValuesToBeInSet(
                    column="a",
                    value_set=[1, 2, 3],
                    result_format={"result_format": "BASIC"},
                ),
                id="same args passed in",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a", id=str(uuid4())),
                gxe.ExpectColumnValuesToNotBeNull(column="a", id=str(uuid4())),
                id="different ids",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a", rendered_content=[]),
                gxe.ExpectColumnValuesToNotBeNull(
                    column="a",
                    rendered_content=[
                        RenderedAtomicContent(
                            name="atomic.prescriptive.summary",
                            value=RenderedAtomicValue(template="Render this string!"),
                            value_type="StringValueType",
                        )
                    ],
                ),
                id="different rendered_content",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a", notes="Note ABC"),
                gxe.ExpectColumnValuesToNotBeNull(column="a", notes="Note 123"),
                id="different notes",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a", meta={"warehouse": "theirs"}),
                gxe.ExpectColumnValuesToNotBeNull(column="a", meta={"warehouse": "ours"}),
                id="different meta",
            ),
        ],
    )
    def test_equalish(self, expectation_a, expectation_b):
        assert ExpectationSuite._expectations_are_equalish(expectation_a, expectation_b)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "expectation_a,expectation_b",
        [
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a"),
                gxe.ExpectColumnValuesToBeUnique(column="b"),
                id="different expectation, different args passed in",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a"),
                gxe.ExpectColumnValuesToBeUnique(column="a"),
                id="different expectation, same args passed in",
            ),
            pytest.param(
                gxe.ExpectColumnValuesToNotBeNull(column="a"),
                gxe.ExpectColumnValuesToNotBeNull(column="b"),
                id="same expectation, different args passed in",
            ),
        ],
    )
    def test_not_equalish(self, expectation_a, expectation_b):
        assert not ExpectationSuite._expectations_are_equalish(expectation_a, expectation_b)


# ### Below this line are mainly existing tests and fixtures that we are in the process of cleaning up  # noqa: E501 # FIXME CoP


@pytest.fixture
def exp2() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_column_values_to_be_in_set",
        kwargs={"column": "b", "value_set": [-1, -2, -3]},
        meta={"notes": "This is an expectation."},
    )


@pytest.fixture
def exp3() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_column_values_to_be_in_set",
        kwargs={
            "column": "b",
            "value_set": [-1, -2, -3],
        },
        meta={"notes": "This is an expectation."},
    )


@pytest.fixture
def exp4() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_column_values_to_be_in_set",
        kwargs={
            "column": "b",
            "value_set": [1, 2, 3],
        },
        meta={"notes": "This is an expectation."},
    )


@pytest.fixture
def column_pair_expectation() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_column_pair_values_to_be_in_set",
        kwargs={
            "column_A": "1",
            "column_B": "b",
            "value_pairs_set": [(1, 1), (2, 2)],
        },
    )


@pytest.fixture
def table_exp1() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_table_columns_to_match_ordered_list",
        kwargs={"column_list": ["a", "b", "c"]},
    )


@pytest.fixture
def table_exp2() -> ExpectationConfiguration:
    return ExpectationConfiguration(
        type="expect_table_row_count_to_be_between",
        kwargs={"min_value": 0, "max_value": 1},
    )


@pytest.fixture
def table_exp3() -> ExpectationConfiguration:
    return ExpectationConfiguration(type="expect_table_row_count_to_equal", kwargs={"value": 1})


@pytest.fixture
def empty_suite() -> ExpectationSuite:
    return ExpectationSuite(
        name="warning",
        expectations=[],
        meta={"notes": "This is an expectation suite."},
    )


@pytest.fixture
def suite_with_table_and_column_expectations(
    expect_column_values_to_be_in_set_col_a_with_meta,
    exp2,
    exp3,
    exp4,
    column_pair_expectation,
    table_exp1,
    table_exp2,
    table_exp3,
) -> ExpectationSuite:
    suite = ExpectationSuite(
        name="warning",
        expectations=[
            expect_column_values_to_be_in_set_col_a_with_meta,
            exp2,
            exp3,
            exp4,
            column_pair_expectation,
            table_exp1,
            table_exp2,
            table_exp3,
        ],
        meta={"notes": "This is an expectation suite."},
    )
    return suite


@pytest.fixture
def baseline_suite(expect_column_values_to_be_in_set_col_a_with_meta, exp2) -> ExpectationSuite:
    return ExpectationSuite(
        name="warning",
        expectations=[expect_column_values_to_be_in_set_col_a_with_meta, exp2],
        meta={"notes": "This is an expectation suite."},
    )


@pytest.mark.unit
def test_expectation_suite_copy(baseline_suite):
    suite_copy = copy(baseline_suite)
    assert suite_copy == baseline_suite
    suite_copy.name = "blarg!"
    assert baseline_suite.name != "blarg"  # copy on primitive properties shouldn't propagate


@pytest.mark.unit
def test_expectation_suite_deepcopy(baseline_suite):
    suite_deepcopy = deepcopy(baseline_suite)
    assert suite_deepcopy == baseline_suite
    suite_deepcopy.name = "blarg!"
    assert baseline_suite.name != "blarg"  # copy on primitive properties shouldn't propagate
    suite_deepcopy.expectation_configurations[0].meta["notes"] = "a different note"
    # deepcopy on deep attributes does not propagate
    assert baseline_suite.expectation_configurations[0].meta["notes"] == "This is an expectation."


@pytest.mark.unit
def test_suite_without_metadata_includes_ge_version_metadata_if_none_is_provided():
    suite = ExpectationSuite("foo")
    assert "great_expectations_version" in suite.meta


@pytest.mark.unit
def test_suite_does_not_overwrite_existing_version_metadata():
    suite = ExpectationSuite(
        "foo",
        meta={"great_expectations_version": "0.0.0"},
    )
    assert "great_expectations_version" in suite.meta
    assert suite.meta["great_expectations_version"] == "0.0.0"


@pytest.mark.unit
def test_suite_with_metadata_includes_ge_version_metadata(baseline_suite):
    assert "great_expectations_version" in baseline_suite.meta


class DataContextSendUsageMessageSpy:
    def __init__(self):
        self.messages = []

    def send_usage_message(
        self,
        event,
        event_payload,
        success,
    ):
        self.messages.append(
            {
                "event": event,
                "event_payload": event_payload,
                "success": success,
            }
        )


@pytest.mark.unit
def test_add_expectation_fails_validation(empty_suite_with_meta: ExpectationSuite):
    suite = empty_suite_with_meta

    expectation_type = "my_fake_expectation"
    kwargs = {"foo": "bar"}
    expectation_configuration = ExpectationConfiguration(
        type=expectation_type,
        kwargs=kwargs,
    )

    with pytest.raises(gx_exceptions.InvalidExpectationConfigurationError) as e:
        suite.add_expectation_configuration(expectation_configuration)

    assert f"{expectation_type} not found" in str(e)


class TestExpectationSuiteAnalytics:
    @pytest.fixture
    def empty_suite(self, in_memory_runtime_context) -> ExpectationSuite:
        return in_memory_runtime_context.suites.add(ExpectationSuite(name="my_suite"))

    @pytest.fixture
    def expect_column_values_to_be_between(self) -> Expectation:
        return gxe.ExpectColumnValuesToBeBetween(column="passenger_count", min_value=1, max_value=6)


@pytest.mark.unit
def test_identifier_bundle_with_existing_id(in_memory_runtime_context):
    context = in_memory_runtime_context
    suite = context.suites.add(ExpectationSuite(name="my_suite"))
    suite_id = suite.id

    assert suite.identifier_bundle() == _IdentifierBundle(
        name="my_suite",
        id=suite_id,
    )


@pytest.mark.unit
def test_identifier_bundle_no_id_raises_error():
    _ = gx.get_context(mode="ephemeral")
    suite = ExpectationSuite(name="my_suite", id=None)

    with pytest.raises(gx_exceptions.ResourceFreshnessAggregateError) as e:
        suite.identifier_bundle()

    assert len(e.value.errors) == 1
    assert isinstance(e.value.errors[0], gx_exceptions.ExpectationSuiteNotAddedError)


@pytest.mark.parametrize(
    "id,is_fresh,num_errors",
    [
        pytest.param(str(uuid.uuid4()), True, 0, id="added"),
        pytest.param(None, False, 1, id="not_added"),
    ],
)
@pytest.mark.unit
def test_is_fresh_is_added(
    in_memory_runtime_context, id: str | None, is_fresh: bool, num_errors: int
):
    context = in_memory_runtime_context
    suite = context.suites.add(ExpectationSuite(name="my_suite"))
    suite.id = id  # Stores will add an ID but manually overriding for test
    diagnostics = suite.is_fresh()

    assert diagnostics.success is is_fresh
    assert len(diagnostics.errors) == num_errors
    assert all(
        isinstance(err, gx_exceptions.ExpectationSuiteNotAddedError) for err in diagnostics.errors
    )


@pytest.mark.unit
def test_is_fresh_freshness(in_memory_runtime_context):
    context = in_memory_runtime_context

    suite = context.suites.add(ExpectationSuite(name="my_suite"))

    suite.expectations = [gxe.ExpectColumnDistinctValuesToBeInSet(column="a", value_set=[1, 2, 3])]

    diagnostics = suite.is_fresh()
    assert diagnostics.success is False
    assert len(diagnostics.errors) == 1
    assert isinstance(diagnostics.errors[0], gx_exceptions.ExpectationSuiteNotFreshError)


@pytest.mark.unit
def test_is_fresh_fails_on_suite_retrieval(in_memory_runtime_context):
    context = in_memory_runtime_context

    suite = context.suites.add(ExpectationSuite(name="my_suite"))
    context.suites.delete(suite.name)

    diagnostics = suite.is_fresh()
    assert diagnostics.success is False
    assert len(diagnostics.errors) == 1
    assert isinstance(diagnostics.errors[0], gx_exceptions.ExpectationSuiteNotFoundError)


@pytest.mark.unit
def test_is_fresh_fails_on_suite_deserialization(in_memory_runtime_context):
    context = in_memory_runtime_context

    suite = context.suites.add(ExpectationSuite(name="my_suite"))

    # Value has changed since initial creation and subsequent retrieval
    suite_dict = {
        "name": "my_suite",
        "expectations": [{"type": "expect_column_values_to_be_between", "kwargs": {}}],
    }
    with mock.patch.object(ExpectationsStore, "get", return_value=suite_dict):
        diagnostics = suite.is_fresh()

    assert diagnostics.success is False
    assert len(diagnostics.errors) == 1
    assert isinstance(diagnostics.errors[0], gx_exceptions.ExpectationSuiteError)


@pytest.mark.unit
def test_is_fresh_ignores_expectation_ordering(in_memory_runtime_context):
    context = in_memory_runtime_context

    expectation_1 = gxe.ExpectColumnMeanToBeBetween(column="first")
    expectation_2 = gxe.ExpectColumnMeanToBeBetween(column="second")
    expectation_3 = gxe.ExpectColumnMeanToBeBetween(column="third")

    suite = context.suites.add(
        ExpectationSuite(
            name="my_suite", expectations=[expectation_1, expectation_2, expectation_3]
        )
    )

    suite_dict = {
        "name": "my_suite",
        # Order of expectations from the store is not the same as the original suite
        "expectations": [
            {"type": e.expectation_type, "kwargs": {"column": e.column}, "id": e.id}
            for e in (expectation_2, expectation_3, expectation_1)
        ],
    }
    with mock.patch.object(ExpectationsStore, "get", return_value=suite_dict):
        diagnostics = suite.is_fresh()

    assert diagnostics.success is True


class TestExpectationSuiteHash:
    @pytest.mark.unit
    def test_hash_consistency_with_equality(self, empty_data_context):
        expectation1 = ExpectColumnValuesToNotBeNull(column="test_column")
        expectation2 = ExpectColumnValuesToNotBeNull(column="test_column")

        suite1 = ExpectationSuite(name="test_suite")
        suite1.add_expectation(expectation1)

        suite2 = ExpectationSuite(name="test_suite")
        suite2.add_expectation(expectation2)

        assert suite1 == suite2
        assert hash(suite1) == hash(suite2)

    @pytest.mark.unit
    def test_hash_different_for_different_names(self, empty_data_context):
        expectation = ExpectColumnValuesToNotBeNull(column="test_column")

        suite1 = ExpectationSuite(name="test_suite_1")
        suite1.add_expectation(expectation)

        suite2 = ExpectationSuite(name="test_suite_2")
        suite2.add_expectation(expectation)

        assert suite1 != suite2
        assert hash(suite1) != hash(suite2)

    @pytest.mark.unit
    def test_hash_different_for_different_expectations(self, empty_data_context):
        expectation1 = ExpectColumnValuesToNotBeNull(column="test_column_1")
        expectation2 = ExpectColumnValuesToNotBeNull(column="test_column_2")

        suite1 = ExpectationSuite(name="test_suite")
        suite1.add_expectation(expectation1)

        suite2 = ExpectationSuite(name="test_suite")
        suite2.add_expectation(expectation2)

        assert suite1 != suite2
        assert hash(suite1) != hash(suite2)

    @pytest.mark.unit
    def test_hash_different_for_different_meta(self, empty_data_context):
        expectation = ExpectColumnValuesToNotBeNull(column="test_column")

        suite1 = ExpectationSuite(name="test_suite", meta={"test": "value1"})
        suite1.add_expectation(expectation)

        suite2 = ExpectationSuite(name="test_suite", meta={"test": "value2"})
        suite2.add_expectation(expectation)

        assert suite1 != suite2
        assert hash(suite1) != hash(suite2)

    @pytest.mark.unit
    def test_hash_different_for_different_suite_parameters(self, empty_data_context):
        expectation = ExpectColumnValuesToNotBeNull(column="test_column")

        suite1 = ExpectationSuite(name="test_suite", suite_parameters={"param1": "value1"})
        suite1.add_expectation(expectation)

        suite2 = ExpectationSuite(name="test_suite", suite_parameters={"param1": "value2"})
        suite2.add_expectation(expectation)

        assert suite1 != suite2
        assert hash(suite1) != hash(suite2)

    @pytest.mark.unit
    def test_hash_stable_across_runs(self, empty_data_context):
        expectation = ExpectColumnValuesToNotBeNull(column="test_column")
        suite = ExpectationSuite(name="test_suite")
        suite.add_expectation(expectation)

        hash1 = hash(suite)
        hash2 = hash(suite)
        hash3 = hash(suite)

        assert hash1 == hash2 == hash3


@pytest.mark.unit
def test_expectation_suite_severity_functionality():
    """Test that severity is properly handled in ExpectationSuite operations."""
    from great_expectations.expectations.metadata_types import FailureSeverity

    # Create a suite with expectations that have different severities
    suite = ExpectationSuite(name="test_suite")

    # Add expectation configuration with default severity
    config1 = ExpectationConfiguration(
        type="expect_column_values_to_not_be_null",
        kwargs={"column": "test_column_1"},
    )
    suite.add_expectation_configuration(config1)
    assert suite.expectations[0].severity == FailureSeverity.CRITICAL

    # Add expectation configuration with custom severity
    config2 = ExpectationConfiguration(
        type="expect_column_values_to_not_be_null",
        kwargs={"column": "test_column_2"},
        severity=FailureSeverity.WARNING,
    )
    suite.add_expectation_configuration(config2)
    assert suite.expectations[1].severity == FailureSeverity.WARNING

    # Test that severity is preserved when accessing expectations
    assert suite.expectations[0].severity == FailureSeverity.CRITICAL
    assert suite.expectations[1].severity == FailureSeverity.WARNING

    # Test that severity is included in serialization
    suite_dict = suite.to_json_dict()
    assert "expectations" in suite_dict
    assert len(suite_dict["expectations"]) == 2
    assert suite_dict["expectations"][0]["severity"] == "critical"
    assert suite_dict["expectations"][1]["severity"] == "warning"

    # Test that severity is preserved when modifying expectations
    suite.expectations[0].severity = FailureSeverity.INFO
    assert suite.expectations[0].severity == FailureSeverity.INFO

    # Note: Current implementation doesn't include severity in equality comparison
    # so expectations with same type/kwargs but different severity are considered equal
    suite2 = ExpectationSuite(name="test_suite")
    config1_copy = ExpectationConfiguration(
        type="expect_column_values_to_not_be_null",
        kwargs={"column": "test_column_1"},
        severity=FailureSeverity.INFO,
    )
    suite2.add_expectation_configuration(config1_copy)

    # Should be equal because severity is not considered in equality
    assert suite.expectations[0] == suite2.expectations[0]
    assert hash(suite.expectations[0]) == hash(suite2.expectations[0])


@pytest.mark.unit
def test_expectation_suite_severity_in_configuration():
    """Test that severity is properly handled in ExpectationConfiguration within suites."""
    from great_expectations.expectations.metadata_types import FailureSeverity

    # Create expectation configuration with custom severity
    config = ExpectationConfiguration(
        type="expect_column_values_to_not_be_null",
        kwargs={"column": "test_column"},
        severity=FailureSeverity.WARNING,
    )

    # Add to suite
    suite = ExpectationSuite(name="test_suite")
    suite.add_expectation_configuration(config)

    # Verify severity is preserved
    assert suite.expectations[0].severity == FailureSeverity.WARNING

    # Test that configuration property preserves severity
    expectation_config = suite.expectations[0].configuration
    assert expectation_config.severity == FailureSeverity.WARNING

    # Test that to_domain_obj preserves severity
    domain_obj = config.to_domain_obj()
    assert domain_obj.severity == FailureSeverity.WARNING
