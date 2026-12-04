from unittest.mock import Mock

import pytest

from backend.ingestion.cms_puf import config, importer


@pytest.mark.parametrize(
    "password_config",
    [
        {},
        {"password": ""},
        {"password": " \t "},
    ],
    ids=["missing", "empty", "whitespace"],
)
def test_invalid_password_is_rejected_before_psycopg_connect(
    tmp_path, monkeypatch, password_config
):
    db_config = {
        "host": "localhost",
        "port": 5432,
        "dbname": "test_db",
        "user": "test_user",
        **password_config,
    }
    monkeypatch.setattr(importer, "DB_CONFIG", db_config)
    connect = Mock()
    monkeypatch.setattr(importer.psycopg2, "connect", connect)

    csv_path = tmp_path / "air-ambulance.csv"
    csv_path.write_text("column\nvalue\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="DB_PASSWORD"):
        importer.import_csv(csv_path)

    connect.assert_not_called()


def test_valid_password_is_passed_to_connection(monkeypatch, tmp_path):
    db_config = {
        "host": "localhost",
        "port": 5432,
        "dbname": "test_db",
        "user": "test_user",
        "password": "test-only-puf-password",
    }
    config.validate_db_config(db_config)
    monkeypatch.setattr(importer, "DB_CONFIG", db_config)

    connection = Mock()
    connect = Mock(return_value=connection)
    monkeypatch.setattr(importer.psycopg2, "connect", connect)

    def stop_after_connection(*_args, **_kwargs):
        raise RuntimeError("test stopped after connection")

    monkeypatch.setattr(importer, "register_source_file", stop_after_connection)

    csv_path = tmp_path / "air-ambulance.csv"
    csv_path.write_text("column\nvalue\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="test stopped after connection"):
        importer.import_csv(csv_path)

    connect.assert_called_once_with(**db_config)
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "password",
    ["", " \t "],
    ids=["empty", "whitespace"],
)
def test_config_validation_rejects_empty_password(password):
    with pytest.raises(RuntimeError, match="Missing database configuration: DB_PASSWORD"):
        config.validate_db_config({"password": password})


def test_config_validation_rejects_missing_password():
    with pytest.raises(RuntimeError, match="Missing database configuration: DB_PASSWORD"):
        config.validate_db_config({})


def test_config_validation_accepts_nonblank_password():
    config.validate_db_config({"password": "configured-password"})
