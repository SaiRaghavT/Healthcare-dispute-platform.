from unittest.mock import Mock

import backend.app.modules.provider_preidr.services.A08_document_processing.repository as repository_module
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
    DocumentRepository,
)


def test_repository_construction_does_not_create_engine_or_reflect_schema():
    engine_calls = []

    def engine_provider():
        engine_calls.append(True)
        raise AssertionError("database engine must be deferred until a query")

    repository = DocumentRepository(engine_provider=engine_provider)

    assert repository._tables == {}
    assert repository._engine is None
    assert engine_calls == []


def test_repository_reflects_schema_once_on_first_database_use(monkeypatch):
    engine = object()
    reflected = Mock(side_effect=lambda *args, **kwargs: object())
    monkeypatch.setattr(repository_module, "Table", reflected)
    repository = DocumentRepository(engine_provider=lambda: engine)

    first_engine, first_table = repository._database("document")
    second_engine, second_table = repository._database("document")

    assert first_engine is second_engine is engine
    assert first_table is second_table
    assert reflected.call_count == 1
