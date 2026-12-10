from pathlib import Path

import pytest

from api import config

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("ENV_FILE", raising=False)
    for name, value in {
        "AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": CLIENT,
        "MISTRAL_DOCUMENT_AI_ENDPOINT": "https://synthetic.cognitiveservices.azure.com",
        "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr", "MODEL_DEPLOYMENT_NAME": "json",
        "AZURE_HOSTED": "false",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("name", [
    "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID", "MISTRAL_DOCUMENT_AI_ENDPOINT",
    "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME",
])
def test_required_configuration_fails_closed(configured, monkeypatch, name):
    monkeypatch.delenv(name)
    with pytest.raises(config.ConfigurationError, match=name):
        config.get_settings()


def test_no_implicit_dotenv_discovery(configured, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("API_ENTRA_CLIENT_ID=do-not-discover\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert config.get_settings().client_id == CLIENT


def test_explicit_dotenv_does_not_override_real_environment(configured, monkeypatch, tmp_path):
    dotenv = tmp_path / ".env_dev"
    dotenv.write_text("MODEL_DEPLOYMENT_NAME=from-file\nAPI_ENTRA_CLIENT_ID=do-not-override\n", encoding="utf-8")
    monkeypatch.delenv("MODEL_DEPLOYMENT_NAME")
    monkeypatch.setenv("ENV_FILE", str(dotenv))
    settings = config.get_settings()
    assert settings.model_deployment == "from-file"
    assert settings.client_id == CLIENT


def test_missing_explicit_file_is_an_error(configured, monkeypatch, tmp_path):
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env_dev"))
    with pytest.raises(config.ConfigurationError):
        config.get_settings()


@pytest.mark.parametrize("endpoint", [
    "http://synthetic.cognitiveservices.azure.com",
    "https://external.invalid", "https://synthetic.cognitiveservices.azure.com/ocr",
    "https://synthetic.cognitiveservices.azure.com?secret=not-used",
    "https://username@synthetic.cognitiveservices.azure.com",
    "https://synthetic.cognitiveservices.azure.com:invalid",
])
def test_ai_endpoint_is_only_a_trusted_azure_base_origin(configured, monkeypatch, endpoint):
    monkeypatch.setenv("MISTRAL_DOCUMENT_AI_ENDPOINT", endpoint)
    with pytest.raises(config.ConfigurationError):
        config.get_settings()


def test_no_project_sdk_configuration_required(configured, monkeypatch):
    monkeypatch.delenv("AI_FOUNDRY_PROJECT_ENDPOINT", raising=False)
    assert config.get_settings().model_deployment == "json"


def test_invalid_identity_mode_cannot_choose_fallback(configured, monkeypatch):
    monkeypatch.setenv("AZURE_HOSTED", "maybe")
    with pytest.raises(config.ConfigurationError):
        config.create_credential()


def test_runtime_has_no_original_repository_dependency():
    root = Path(__file__).resolve().parents[1]
    for directory in ("api", "ui"):
        for file in (root / directory).glob("*.py"):
            text = file.read_text(encoding="utf-8")
            for forbidden in ("DefaultAzureCredential", "ClientSecretCredential", "EnvironmentCredential", "TOOLS_API_KEY", "API_ENTRA_CLIENT_SECRET", "challenge-2", "sys.path"):
                assert forbidden not in text, (file.name, forbidden)
