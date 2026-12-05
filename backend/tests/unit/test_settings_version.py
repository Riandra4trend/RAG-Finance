import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config.version import DEV_VERSION, resolve_app_version
from backend.tests.conftest import make_settings

PRODUCTION = {"app_env": "production", "auth_enabled": True, "secret_key": "s" * 40}


def test_debug_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="DEBUG must be false"):
        make_settings(debug=True, **PRODUCTION)
    assert make_settings(debug=True).debug is True


@pytest.mark.parametrize(
    ("overrides", "level"),
    [({}, "DEBUG"), (PRODUCTION, "INFO"), ({"log_level": "warn"}, "WARNING"), ({"log_level": " error "}, "ERROR")],
)
def test_log_level_defaults_per_environment(overrides: dict, level: str) -> None:
    assert make_settings(**{"log_level": "", **overrides}).log_level == level


def test_unknown_log_level_is_refused() -> None:
    with pytest.raises(ValidationError, match="LOG_LEVEL must be one of"):
        make_settings(log_level="verbose")


def test_version_comes_from_package_json_then_app_version_then_dev(tmp_path: Path) -> None:
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"name": "rag-finance", "version": "2.3.4"}), encoding="utf-8")
    assert resolve_app_version("9.9.9", package) == "2.3.4"
    missing = tmp_path / "missing" / "package.json"
    assert resolve_app_version("1.0.7", missing) == "1.0.7"
    assert resolve_app_version("", missing) == DEV_VERSION


def test_unreadable_package_json_is_logged_and_skipped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    package = tmp_path / "package.json"
    package.write_text("{not json", encoding="utf-8")
    assert resolve_app_version("1.2.0", package) == "1.2.0"
    [record] = [record for record in caplog.records if record.getMessage() == "package_version_unreadable"]
    assert "JSONDecodeError" in record.error  # type: ignore[attr-defined]
