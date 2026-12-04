"""Unit tests for centralized runtime settings."""

from pathlib import Path

import pytest

from inspection_trace.config import SettingsError, get_settings


def test_settings_defaults_and_env_overrides_without_stale_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # Ensure no ambient .env file affects defaults.
    for name in (
        "DATABASE_URL",
        "INSPECTION_SCENARIO_ROOT",
        "INSPECTION_TEMPLATE_MODEL_URL",
        "INSPECTION_TEMPLATE_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    defaults = get_settings()
    assert defaults.database_url is None
    assert defaults.inspection_scenario_root == Path("out/scenarios")
    assert defaults.inspection_template_model_url == ""
    assert defaults.inspection_template_model == ""
    with pytest.raises(SettingsError):
        defaults.require_database_url()

    monkeypatch.setenv("DATABASE_URL", "   ")
    with pytest.raises(SettingsError):
        get_settings().require_database_url()

    custom_root = tmp_path / "custom-scenarios"
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/db")
    monkeypatch.setenv("INSPECTION_SCENARIO_ROOT", str(custom_root))
    monkeypatch.setenv("INSPECTION_TEMPLATE_MODEL_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("INSPECTION_TEMPLATE_MODEL", "local-qwen")

    updated = get_settings()
    assert updated.require_database_url() == "postgresql+psycopg://u:p@127.0.0.1:5432/db"
    assert updated.inspection_scenario_root == custom_root
    assert updated.inspection_template_model_url == "http://127.0.0.1:8080/v1"
    assert updated.inspection_template_model == "local-qwen"
