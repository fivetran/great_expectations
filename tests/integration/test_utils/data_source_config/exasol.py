from datetime import datetime
from typing import Mapping, Optional

import pandas as pd
import pytest

from great_expectations.compatibility.sqlalchemy import sqltypes
from great_expectations.compatibility.typing_extensions import override
from great_expectations.data_context import AbstractDataContext
from great_expectations.datasource.fluent.sql_datasource import TableAsset
from tests.integration.sql_session_manager import SessionSQLEngineManager
from tests.integration.test_utils.data_source_config.backend_spec import SqlBackendSpec
from tests.integration.test_utils.data_source_config.base import BatchTestSetup
from tests.integration.test_utils.data_source_config.data_source_spec import (
    CiLaneRef,
    DataSourceProvisioning,
    SupportTier,
)
from tests.integration.test_utils.data_source_config.registry import register_sql_config
from tests.integration.test_utils.data_source_config.sql import SQLBatchTestSetup
from tests.integration.test_utils.data_source_config.sql_config import SqlDatasourceTestConfig
from tests.integration.test_utils.execution_engine_kind import ExecutionEngineKind


@register_sql_config
class ExasolDatasourceTestConfig(SqlDatasourceTestConfig):
    DATA_SOURCE_SPEC = SqlBackendSpec(
        label="exasol",
        public_name="Exasol",
        marker="exasol",
        provisioning=DataSourceProvisioning.LOCAL_CONTAINER,
        execution_engine=ExecutionEngineKind.SQL,
        fluent_types=frozenset({"sql"}),
        ci_lane=CiLaneRef(workflow_job="marker-tests", marker_token="exasol"),
        # Exasol has first-class schemas, so the shared schema isolation applies. Teardown
        # drops tables before the schema, keeping the bare `DROP SCHEMA` valid. Identifiers
        # fold to upper case, and the generated names are legal unquoted, so both agree.
        uses_schema=True,
        # Exasol has real transactions and the driver commits explicitly, matching the
        # shared default.
        column_type_overrides={
            # Exasol's VARCHAR requires a length; a bare one is a parse error.
            str: sqltypes.VARCHAR(255),
            # Exasol has no DATETIME type; TIMESTAMP is the one it declares.
            datetime: sqltypes.TIMESTAMP,
            pd.Timestamp: sqltypes.TIMESTAMP,
        },
        dev_requirements_file="reqs/requirements-dev-exasol.txt",
        task_runner_marker="exasol",
        container_service="exasol",
        tiers=frozenset({SupportTier.CURATED_SQL, SupportTier.FLUENT_API}),
    )

    @override
    def create_batch_setup(
        self,
        request: pytest.FixtureRequest,
        data: pd.DataFrame,
        extra_data: Mapping[str, pd.DataFrame],
        context: AbstractDataContext,
        engine_manager: Optional[SessionSQLEngineManager] = None,
    ) -> BatchTestSetup:
        return ExasolBatchTestSetup(
            data=data,
            config=self,
            extra_data=extra_data,
            table_name=self.table_name,
            context=context,
            engine_manager=engine_manager,
        )


class ExasolBatchTestSetup(SQLBatchTestSetup[ExasolDatasourceTestConfig]):
    # `exa+websocket` is the pure-Python driver chain this lane installs; there is no ODBC
    # path. `sys`/`exasol` are the image's built-in credentials, so no CI secret is needed.
    _BASE_CONNECTION_STRING = "exa+websocket://sys:exasol@127.0.0.1:8563"

    # Exasol requires TLS, and the container generates a self-signed certificate at start,
    # so its fingerprint is unknowable here; disabling verification suits a throwaway local
    # container.
    _SSL_QUERY = "SSLCertificate=SSL_VERIFY_NONE"

    @override
    def build_connection_string(self, schema: str | None = None) -> str:
        # This dialect takes the schema to open as the URL's path segment, so a schema-targeting
        # string is the base string plus that path.
        path = f"/{schema}" if schema else ""
        return f"{self._BASE_CONNECTION_STRING}{path}?{self._SSL_QUERY}"

    @override
    def make_asset(self) -> TableAsset:
        # No Exasol-specific fluent datasource exists, so this reaches its datasource through the
        # dialect-agnostic SQL datasource instead.
        return self.context.data_sources.add_sql(
            name=self._random_resource_name(),
            connection_string=self.build_connection_string(schema=self.schema),
        ).add_table_asset(
            name=self._random_resource_name(),
            table_name=self.table_name,
        )
