import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from scripts import containers, deploy


def sample_config():
    return {
        "AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111",
        "AZURE_TENANT_ID": "22222222-2222-4222-8222-222222222222",
        "API_ENTRA_CLIENT_ID": "33333333-3333-4333-8333-333333333333",
        "AZURE_LOCATION": "swedencentral", "AZURE_RESOURCE_GROUP": "rg-intake",
        "AZURE_ACR_NAME": "testquoteregistry", "AZURE_CONTAINERAPP_ENVIRONMENT": "cae-intake",
        "AZURE_CONTAINERAPP_NAME": "ca-intake", "AZURE_IDENTITY_NAME": "id-intake",
        "AZURE_AI_ACCOUNT_NAME": "ai-intake", "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr",
        "MODEL_DEPLOYMENT_NAME": "extract",
    }


def write_env(tmp_path, values):
    path = tmp_path / ".env_test"
    path.write_text("\n".join(f"{key}={value}" for key, value in values.items()))
    return path


def test_env_defaults_and_resource_reuse_groups(tmp_path):
    config = sample_config()
    config["AZURE_AI_RESOURCE_GROUP"] = "rg-existing"
    config["AZURE_ACR_RESOURCE_GROUP"] = ""
    parsed = deploy.load_config(write_env(tmp_path, config))
    assert parsed["AZURE_AI_RESOURCE_GROUP"] == "rg-existing"
    assert parsed["AZURE_ACR_RESOURCE_GROUP"] == "rg-intake"


@pytest.mark.parametrize("key", ["API_KEY", "CLIENT_SECRET", "ACCESS_TOKEN", "PASSWORD"])
def test_deployment_and_containers_reject_credential_settings(tmp_path, key):
    config = sample_config() | {key: "synthetic-not-a-credential"}
    path = write_env(tmp_path, config)
    with pytest.raises(deploy.DeploymentError, match="Credential"):
        deploy.load_config(path)
    with pytest.raises(containers.ContainerError, match="Credentials"):
        containers.load_runtime(path)


def catalog_model(version="1", default=False):
    return {
        "name": "mistral-document-ai-2505", "format": "MistralAI", "version": version,
        "isDefaultVersion": default, "lifecycleStatus": "GenerallyAvailable",
        "skus": [{"name": "GlobalStandard", "capacity": {"minimum": 1, "maximum": 10, "step": 1}}],
    }


def test_model_catalog_selects_real_format_and_default_not_guessed_format():
    selected = deploy.choose_model([catalog_model("1"), catalog_model("2", True)], {}, "OCR")
    assert selected["properties"]["model"] == {
        "name": "mistral-document-ai-2505", "format": "MistralAI", "version": "2",
    }


def test_model_ambiguity_and_unsupported_capacity_fail():
    with pytest.raises(deploy.DeploymentError, match="unambiguous"):
        deploy.choose_model([catalog_model("1"), catalog_model("2")], {}, "OCR")
    with pytest.raises(deploy.DeploymentError, match="supported range"):
        deploy.choose_model([catalog_model()], {"OCR_MODEL_CAPACITY": "11"}, "OCR")


def test_existing_model_deployments_are_never_replaced():
    az = Mock()
    az.run.return_value = [
        {"name": name, "properties": {"provisioningState": "Succeeded"}}
        for name in ("ocr", "extract")
    ]
    deploy.ensure_deployments(az, {"id": "/synthetic/account"}, sample_config() | {"AZURE_AI_RESOURCE_GROUP": "rg"})
    assert az.run.call_count == 1


def test_failed_existing_model_is_not_overwritten_or_accepted():
    az = Mock()
    az.run.return_value = [
        {"name": name, "properties": {"provisioningState": "Failed"}}
        for name in ("ocr", "extract")
    ]
    with pytest.raises(deploy.DeploymentError, match="Failed"):
        deploy.ensure_deployments(az, {"id": "/synthetic/account"}, sample_config() | {"AZURE_AI_RESOURCE_GROUP": "rg"})
    assert az.run.call_count == 1


def test_permission_failure_is_not_treated_as_missing_model():
    az = Mock()
    az.run.side_effect = deploy.DeploymentError("permission denied")
    with pytest.raises(deploy.DeploymentError, match="permission"):
        deploy.ensure_deployments(az, {"id": "/synthetic/account"}, sample_config() | {"AZURE_AI_RESOURCE_GROUP": "rg"})
    assert az.run.call_count == 1


def test_rest_json_uses_ephemeral_file_to_preserve_windows_quoting():
    az = object.__new__(deploy.Azure)
    original = {"properties": {"model": {"format": "MistralAI"}}}
    files = []

    def observe(args):
        body = args[args.index("--body") + 1]
        assert body.startswith("@")
        path = Path(body[1:])
        files.append(path)
        assert json.loads(path.read_text()) == original

    az._run = observe
    az.run("rest", "--method", "put", "--body", json.dumps(original))
    assert not files[0].exists()


@pytest.mark.parametrize("engine_name", ["docker", "podman"])
def test_container_commands_use_same_images_loopback_and_shared_network(engine_name):
    engine = Mock()
    engine.name = engine_name
    engine.cache_mount.return_value = "test-cache:/home/runtime/.azure"
    with patch.object(containers, "container_labels", return_value=None):
        containers.start(engine, "test-project", {"AZURE_TENANT_ID": "synthetic"})
    api, ui = [call.args for call in engine.run.call_args_list]
    assert api[-1] == "quote-intake-api:local"
    assert "127.0.0.1:8000:8000" in api
    assert "127.0.0.1:8501:8501" in api
    assert "container:test-project-api" in ui
    assert "API_URL=http://localhost:8000" in ui
    assert ui[-1] == "quote-intake-ui:local"


def test_podman_only_uses_ownership_mapping_for_named_auth_volume():
    engine = object.__new__(containers.Engine)
    engine.name = "podman"
    assert engine.cache_mount("test") == "test-azure:/home/runtime/.azure:U"
    engine.name = "docker"
    assert engine.cache_mount("test") == "test-azure:/home/runtime/.azure"


def test_down_refuses_unowned_container():
    engine = Mock()
    with patch.object(containers, "container_labels", return_value={containers.LABEL: "another-project"}):
        with pytest.raises(containers.ContainerError, match="not owned"):
            containers.down(engine, "test")
    engine.run.assert_not_called()


def test_cache_refuses_unowned_authentication_volume():
    engine = Mock()
    engine.run.side_effect = ["test-azure", json.dumps([{"Labels": {containers.LABEL: "another-project"}}])]
    with pytest.raises(containers.ContainerError, match="not owned"):
        containers.ensure_cache(engine, "test")


def test_package_mirror_cannot_carry_credentials_or_disable_https():
    for url in ("http://example.test/simple", "https://user:pass@example.test/simple", "https://example.test/?token=synthetic"):
        with pytest.raises(containers.ContainerError, match="HTTPS"):
            containers.build(Mock(), url)


def test_project_names_isolate_environment_paths(tmp_path):
    assert containers.project_name(tmp_path / ".env_dev") != containers.project_name(tmp_path / "other" / ".env_dev")
