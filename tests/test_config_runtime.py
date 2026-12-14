from pathlib import Path

import pytest

from api import config

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.delenv("API_ENTRA_TENANT_ID", raising=False)
    for name, value in {
        "AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": CLIENT,
        "MISTRAL_DOCUMENT_AI_ENDPOINT": "https://synthetic.cognitiveservices.azure.com",
        "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr", "MODEL_DEPLOYMENT_NAME": "json",
        "AZURE_AI_PROJECT_NAME": "test-project",
        "AZURE_AI_PROJECT_ENDPOINT": "https://synthetic.services.ai.azure.com/api/projects/test-project",
        "AZURE_HOSTED": "false",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("name", [
    "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID", "MISTRAL_DOCUMENT_AI_ENDPOINT",
    "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME",
    "AZURE_AI_PROJECT_NAME", "AZURE_AI_PROJECT_ENDPOINT",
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


@pytest.mark.parametrize("endpoint", [
    "https://different.services.ai.azure.com/api/projects/test-project",
    "https://synthetic.services.ai.azure.com/api/projects/other-project",
    "https://synthetic.cognitiveservices.azure.com/api/projects/test-project",
    "https://synthetic.services.ai.azure.com/api/projects/test-project?token=invalid",
    "https://user@synthetic.services.ai.azure.com/api/projects/test-project",
    "http://synthetic.services.ai.azure.com/api/projects/test-project",
    "https://synthetic.services.ai.azure.com:invalid/api/projects/test-project",
])
def test_project_must_belong_to_chosen_account_and_name(configured, monkeypatch, endpoint):
    monkeypatch.setenv("AZURE_AI_PROJECT_ENDPOINT", endpoint)
    with pytest.raises(config.ConfigurationError, match="PROJECT_ENDPOINT"):
        config.get_settings()


def test_invalid_identity_mode_cannot_choose_fallback(configured, monkeypatch):
    monkeypatch.setenv("AZURE_HOSTED", "maybe")
    with pytest.raises(config.ConfigurationError):
        config.create_credential()


def test_api_issuer_can_differ_from_foundry_identity_tenant(configured, monkeypatch):
    api_tenant = "33333333-3333-4333-8333-333333333333"
    monkeypatch.setenv("API_ENTRA_TENANT_ID", api_tenant)
    settings = config.get_settings()
    assert settings.tenant_id == api_tenant
    assert settings.issuer == f"https://login.microsoftonline.com/{api_tenant}/v2.0"
    calls = []
    monkeypatch.setattr(config, "AzureCliCredential", lambda **kwargs: calls.append(kwargs))
    config.create_credential()
    config.create_credential(for_api=True)
    assert calls == [{"tenant_id": TENANT, "process_timeout": 60},
                     {"tenant_id": api_tenant, "process_timeout": 60}]


@pytest.mark.parametrize("value", ["not-a-tenant", "common", "organizations"])
def test_explicit_api_tenant_must_be_one_directory(configured, monkeypatch, value):
    monkeypatch.setenv("API_ENTRA_TENANT_ID", value)
    with pytest.raises(config.ConfigurationError, match="API_ENTRA_TENANT_ID"):
        config.get_settings()


def test_hosted_ui_cannot_use_identity_across_tenants(configured, monkeypatch):
    monkeypatch.setenv("API_ENTRA_TENANT_ID", "33333333-3333-4333-8333-333333333333")
    monkeypatch.setenv("AZURE_HOSTED", "true")
    with pytest.raises(config.ConfigurationError, match="managed identity"):
        config.create_credential(for_api=True)


def test_runtime_has_no_original_repository_dependency():
    root = Path(__file__).resolve().parents[1]
    for directory in ("api", "ui"):
        for file in (root / directory).glob("*.py"):
            text = file.read_text(encoding="utf-8")
            for forbidden in ("DefaultAzureCredential", "ClientSecretCredential", "EnvironmentCredential", "TOOLS_API_KEY", "API_ENTRA_CLIENT_SECRET", "challenge-2", "sys.path"):
                assert forbidden not in text, (file.name, forbidden)
