import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, Mock, patch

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
        "AZURE_AI_PROJECT_NAME": "quote-intake",
        "AZURE_LOG_ANALYTICS_WORKSPACE_NAME": "log-intake",
        "AZURE_APPLICATION_INSIGHTS_NAME": "appi-intake",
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
    assert parsed["API_ENTRA_TENANT_ID"] == config["AZURE_TENANT_ID"]


def test_deployment_validates_separate_token_tenant(tmp_path):
    values = sample_config() | {"API_ENTRA_TENANT_ID": "44444444-4444-4444-8444-444444444444"}
    parsed = deploy.load_config(write_env(tmp_path, values))
    assert parsed["API_ENTRA_TENANT_ID"] == values["API_ENTRA_TENANT_ID"]
    assert parsed["AZURE_TENANT_ID"] == values["AZURE_TENANT_ID"]
    with pytest.raises(deploy.DeploymentError, match="API_ENTRA_TENANT_ID"):
        deploy.load_config(write_env(tmp_path, values | {"API_ENTRA_TENANT_ID": "common"}))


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


def test_missing_model_name_is_distinguished_from_sku_or_version_ambiguity():
    other_model = catalog_model() | {"name": "another-catalog-model"}
    settings = {
        "OCR_MODEL_NAME": "mistral-document-ai-2505", "OCR_MODEL_VERSION": "1",
        "OCR_MODEL_SKU": "DataZoneStandard", "OCR_MODEL_CAPACITY": "1",
    }
    with pytest.raises(deploy.DeploymentError, match="OCR_MODEL_NAME='mistral-document-ai-2505'.*not listed") as error:
        deploy.choose_model([other_model], settings, "OCR")
    assert "configured account" in str(error.value)
    assert "version='1'" in str(error.value) and "SKU='DataZoneStandard'" in str(error.value)


def test_explicit_ocr_datazone_settings_are_used_unchanged_when_listed():
    model = catalog_model() | {
        "format": "Mistral AI",
        "skus": [{"name": "DataZoneStandard", "capacity": {"default": 1, "maximum": 1000}}],
    }
    selected = deploy.choose_model([model], {
        "OCR_MODEL_NAME": "mistral-document-ai-2505", "OCR_MODEL_VERSION": "1",
        "OCR_MODEL_SKU": "DataZoneStandard", "OCR_MODEL_CAPACITY": "1",
    }, "OCR")
    assert selected == {
        "sku": {"name": "DataZoneStandard", "capacity": 1},
        "properties": {"model": {"format": "Mistral AI", "name": "mistral-document-ai-2505", "version": "1"}},
    }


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


@pytest.fixture
def offline_azure(monkeypatch):
    monkeypatch.setattr(deploy.shutil, "which", lambda _name: "az.exe")
    return deploy.Azure({})


@pytest.mark.parametrize(("args", "subscription_scoped"), [
    (("ad", "signed-in-user", "show", "--query", "id"), False),
    (("resource", "show", "--ids", "/synthetic/resource"), True),
])
def test_azure_scopes_arm_but_not_entra_commands(offline_azure, args, subscription_scoped):
    offline_azure.subscription = "11111111-1111-4111-8111-111111111111"

    def cli(command, **_kwargs):
        if command[1] == "ad" and "--subscription" in command:
            return subprocess.CompletedProcess(command, 2, stdout="", stderr="unrecognized arguments: --subscription")
        assert ("--subscription" in command) is subscription_scoped
        if subscription_scoped:
            assert command[command.index("--subscription") + 1] == offline_azure.subscription
        return subprocess.CompletedProcess(command, 0, stdout='"synthetic-result"', stderr="")

    with patch.object(deploy.subprocess, "run", side_effect=cli):
        assert offline_azure.run(*args) == "synthetic-result"


@pytest.mark.parametrize(("args", "error"), [
    (
        ("containerapp", "list", "--resource-group", "rg-synthetic"),
        "HTTPError: Service Unavailable(<!DOCTYPE html>)\n"
        "json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes",
    ),
    (("containerapp", "env", "list"), "ERROR: (ServiceUnavailable) Please retry later"),
    (("rest", "--method", "get", "--url", "https://example.test"), "ERROR: Status Code: 429"),
    (("group", "show", "--name", "rg-synthetic"), "ERROR: HTTP 504"),
])
def test_azure_read_retries_transient_errors_then_returns_real_result(offline_azure, args, error, capsys):
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr=error)
    succeeded = subprocess.CompletedProcess([], 0, stdout='[{"name": "synthetic-app"}]', stderr="")
    with patch.object(deploy.subprocess, "run", side_effect=[failed, failed, succeeded]) as run, \
            patch.object(deploy.time, "sleep") as sleep:
        assert offline_azure.run(*args) == [{"name": "synthetic-app"}]
    assert run.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [5, 10]
    assert "retrying" in capsys.readouterr().err.lower()


def test_azure_read_exhaustion_fails_instead_of_returning_an_empty_list(offline_azure, capsys):
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr="ERROR: Service Unavailable")
    with patch.object(deploy.subprocess, "run", return_value=failed) as run, \
            patch.object(deploy.time, "sleep") as sleep:
        with pytest.raises(deploy.DeploymentError, match="after 4 attempts"):
            offline_azure.run("containerapp", "list", "--resource-group", "rg-synthetic")
    assert run.call_count == 4
    assert [call.args[0] for call in sleep.call_args_list] == [5, 10, 20]
    assert "Service Unavailable" in capsys.readouterr().err


@pytest.mark.parametrize(("args", "error"), [
    (("containerapp", "list"), "ERROR: (AuthorizationFailed) Access denied: HTTP 403"),
    (("containerapp", "list"), "json.decoder.JSONDecodeError: Expecting property name"),
    (("containerapp", "update", "--name", "synthetic-app"), "ERROR: Service Unavailable"),
    (("rest", "--method", "put", "--url", "https://example.test"), "ERROR: HTTP 503"),
])
def test_azure_does_not_retry_permanent_errors_or_writes(offline_azure, args, error, capsys):
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr=error)
    with patch.object(deploy.subprocess, "run", return_value=failed) as run, \
            patch.object(deploy.time, "sleep") as sleep:
        with pytest.raises(deploy.DeploymentError, match="Azure command failed"):
            offline_azure.run(*args)
    assert run.call_count == 1
    sleep.assert_not_called()
    assert error in capsys.readouterr().err


def test_azure_invalid_success_output_is_not_retried_or_accepted(offline_azure):
    result = subprocess.CompletedProcess([], 0, stdout="<html>Service Unavailable</html>", stderr="")
    with patch.object(deploy.subprocess, "run", return_value=result) as run, \
            patch.object(deploy.time, "sleep") as sleep:
        with pytest.raises(deploy.DeploymentError, match="unexpected output"):
            offline_azure.run("containerapp", "list")
    assert run.call_count == 1
    sleep.assert_not_called()


@pytest.mark.parametrize("existing", [False, True])
def test_role_lookup_keeps_resource_scope_and_reuses_existing_assignments(existing):
    az = Mock()
    principal = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    scope = "/subscriptions/synthetic/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai/projects/project"
    role = "Foundry User"

    def run(*args):
        if args[:3] == ("role", "assignment", "list"):
            if "--all" in args and "--scope" in args:
                raise deploy.DeploymentError("group or scope are not required when --all is used")
            assert args[args.index("--scope") + 1] == scope
            assignments = [{"principalId": "another-principal", "roleDefinitionName": role}]
            if existing:
                assignments.append({"principalId": principal.upper(), "roleDefinitionName": role})
            return assignments
        assert args[:3] == ("role", "assignment", "create")
        return {}

    az.run.side_effect = run
    deploy.ensure_role(az, principal, scope, role)
    if existing:
        assert az.run.call_count == 1
    else:
        assert az.run.call_count == 2
        created = az.run.call_args.args
        assert created[created.index("--scope") + 1] == scope
        assert created[created.index("--assignee-object-id") + 1] == principal


@pytest.mark.skipif(sys.platform != "win32", reason="Reproduces Windows batch-file argument parsing")
def test_windows_batch_launcher_preserves_graph_url_and_literal_arguments(tmp_path, monkeypatch):
    root = tmp_path / "Azure CLI & tools"
    launcher = root / "wbin" / "az.cmd"
    launcher.parent.mkdir(parents=True)
    cli_python = root / "python.exe"
    cli_python.touch()
    echo = "import json, sys; print(json.dumps(sys.argv[1:]))"
    launcher.write_text(
        f'@echo off\n@"{sys.executable}" -I -c "{echo}" %*\n',
        encoding="utf-8", newline="\r\n",
    )
    real_run = subprocess.run

    def run_offline(command, **kwargs):
        if command[0] == str(cli_python):
            assert command[1:5] == ["-I", "-B", "-m", "azure.cli"]
            assert kwargs["env"]["AZ_INSTALLER"] == "MSI"
            command = [sys.executable, "-I", "-c", echo, *command[5:]]
        return real_run(command, **kwargs)

    monkeypatch.setattr(deploy.shutil, "which", lambda _name: str(launcher))
    monkeypatch.setattr(deploy.subprocess, "run", run_offline)
    monkeypatch.setenv("QUOTE_INTAKE_TEST_VARIABLE", "must-not-expand")
    args = [
        "rest", "--method", "get", "--url",
        "https://graph.microsoft.com/v1.0/applications?%24filter=appId+eq+guid&%24select=id%2CappId",
        "--query", "%QUOTE_INTAKE_TEST_VARIABLE%",
    ]
    assert deploy.Azure({}).run(*args) == [*args, "--only-show-errors", "--output", "json"]


def test_windows_batch_launcher_without_cli_python_fails_without_executing_a_shell(tmp_path, monkeypatch):
    launcher = tmp_path / "wbin" / "az.CMD"
    monkeypatch.setattr(deploy.sys, "platform", "win32")
    monkeypatch.setattr(deploy.shutil, "which", lambda _name: str(launcher))
    with patch.object(deploy.subprocess, "run") as run:
        with pytest.raises(deploy.DeploymentError, match="Repair the Azure CLI installation"):
            deploy.Azure({})
    run.assert_not_called()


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


def foundry_account(**properties):
    return {
        "id": "/subscriptions/synthetic/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai",
        "name": "ai", "kind": "AIServices", "location": "swedencentral",
        "properties": {"allowProjectManagement": True, "endpoint": "https://ai.cognitiveservices.azure.com", **properties},
    }


def foundry_project():
    return {
        "id": foundry_account()["id"] + "/projects/quote-intake", "name": "quote-intake",
        "properties": {"provisioningState": "Succeeded", "endpoints": {
            "AI Foundry API": "https://ai.services.ai.azure.com/api/projects/quote-intake",
        }},
    }


@pytest.mark.parametrize("existing", [True, False])
def test_foundry_project_is_reused_or_created_without_overwriting(existing):
    az = Mock()
    project = foundry_project()
    az.run.side_effect = (
        [{"value": [project]}, project] if existing
        else [{"value": []}, {}, project]
    )
    selected, endpoint = deploy.ensure_project(az, foundry_account(), sample_config())
    assert selected == project and endpoint == project["properties"]["endpoints"]["AI Foundry API"]
    writes = [call.args for call in az.run.call_args_list if "put" in call.args]
    assert len(writes) == (0 if existing else 1)
    if writes:
        payload = json.loads(writes[0][writes[0].index("--body") + 1])
        assert payload["location"] == "swedencentral"
        assert payload["identity"]["type"] == "SystemAssigned"


def test_project_permission_failure_and_incompatible_accounts_fail_closed():
    az = Mock()
    for account in (foundry_account(allowProjectManagement=False), foundry_account() | {"kind": "OpenAI"}):
        with pytest.raises(deploy.DeploymentError, match="Foundry AIServices"):
            deploy.ensure_project(az, account, sample_config())
    az.run.assert_not_called()
    az.run.side_effect = deploy.DeploymentError("permission denied")
    with pytest.raises(deploy.DeploymentError, match="permission"):
        deploy.ensure_project(az, foundry_account(), sample_config())
    assert az.run.call_count == 1


def test_project_endpoint_mismatch_stops_reuse():
    az = Mock()
    az.run.side_effect = [{"value": [foundry_project()]}, foundry_project()]
    with pytest.raises(deploy.DeploymentError, match="differs"):
        deploy.ensure_project(az, foundry_account(), sample_config() | {
            "AZURE_AI_PROJECT_ENDPOINT": "https://ai.services.ai.azure.com/api/projects/another",
        })


@pytest.mark.parametrize("existing", [True, False])
def test_monitoring_is_reused_or_created_with_entra_auth(existing):
    workspace = {"id": "/synthetic/workspace", "name": "log-intake"}
    insights = {
        "id": "/synthetic/insights", "name": "appi-intake",
        "properties": {"WorkspaceResourceId": workspace["id"], "DisableLocalAuth": True, "ConnectionString": "routing-only"},
    }
    az = Mock()
    az.run.side_effect = (
        [[workspace], {"value": [insights]}] if existing
        else [[], workspace, {"value": []}, insights]
    )
    selected = deploy.ensure_monitoring(az, sample_config() | {"AZURE_MONITOR_RESOURCE_GROUP": "rg"})
    assert selected == insights
    if existing:
        assert az.run.call_count == 2
    else:
        payload = json.loads(az.run.call_args.args[-1])
        assert payload["properties"]["DisableLocalAuth"] is True
        assert payload["properties"]["WorkspaceResourceId"] == workspace["id"]


@pytest.mark.parametrize("properties", [
    {"WorkspaceResourceId": "/another/workspace", "DisableLocalAuth": True},
    {"WorkspaceResourceId": "/synthetic/workspace", "DisableLocalAuth": False},
])
def test_monitoring_reuse_does_not_weaken_authentication_or_change_workspaces(properties):
    az = Mock()
    az.run.side_effect = [
        [{"id": "/synthetic/workspace", "name": "log-intake"}],
        {"value": [{"name": "appi-intake", "properties": properties}]},
    ]
    with pytest.raises(deploy.DeploymentError):
        deploy.ensure_monitoring(az, sample_config() | {"AZURE_MONITOR_RESOURCE_GROUP": "rg"})
    assert az.run.call_count == 2


@pytest.mark.parametrize("express", [False, True])
@pytest.mark.parametrize("existing_app", [False, True])
@pytest.mark.parametrize("separate_api_tenant", [False, True])
def test_deployment_wires_project_and_monitoring_without_printing_telemetry_routing(
    capsys, express, existing_app, separate_api_tenant,
):
    config = sample_config() | {
        key: "rg-intake" for key in (
            "AZURE_ACR_RESOURCE_GROUP", "AZURE_ENVIRONMENT_RESOURCE_GROUP",
            "AZURE_AI_RESOURCE_GROUP", "AZURE_MONITOR_RESOURCE_GROUP",
        )
    }
    if separate_api_tenant:
        config["API_ENTRA_TENANT_ID"] = "44444444-4444-4444-8444-444444444444"
    account, project = foundry_account(), foundry_project()
    account["name"] = config["AZURE_AI_ACCOUNT_NAME"]
    endpoint = project["properties"]["endpoints"]["AI Foundry API"]
    insights = {"id": "/synthetic/insights", "properties": {"ConnectionString": "PRIVATE_ROUTING_IDENTIFIER"}}
    identity = {"id": "/synthetic/identity", "name": config["AZURE_IDENTITY_NAME"],
                "principalId": "synthetic-principal", "clientId": "synthetic-client"}
    environment = {
        "id": "/synthetic/environment", "name": config["AZURE_CONTAINERAPP_ENVIRONMENT"],
        "properties": {"environmentMode": "Express" if express else "WorkloadProfiles"},
    }
    az = Mock()

    def run(*args):
        prefix = args[:3]
        if prefix == ("account", "show"):
            return {"tenantId": config["AZURE_TENANT_ID"]}
        if prefix == ("group", "list"):
            return [{"name": "rg-intake"}]
        if prefix == ("containerapp", "list", "--resource-group"):
            return [{"name": config["AZURE_CONTAINERAPP_NAME"],
                     "properties": {"environmentId": environment["id"]}}] if existing_app else []
        if prefix == ("provider", "show", "--namespace"):
            return {"registrationState": "Registered"}
        if prefix == ("cognitiveservices", "account", "list"):
            return [account]
        if prefix == ("rest", "--method", "get"):
            return account
        if prefix == ("acr", "list", "--resource-group"):
            return [{"id": "/synthetic/acr", "name": config["AZURE_ACR_NAME"],
                     "loginServer": "registry.azurecr.io"}]
        if prefix == ("acr", "config", "authentication-as-arm"):
            return {"status": "enabled"}
        if prefix == ("identity", "list", "--resource-group"):
            return [identity]
        if prefix == ("containerapp", "env", "list"):
            return [environment]
        if prefix == ("acr", "build", "--registry"):
            return None
        if prefix in (("containerapp", "identity", "assign"), ("containerapp", "registry", "set")):
            return None
        if prefix in (("containerapp", "create", "--name"), ("containerapp", "update", "--name")):
            return {"properties": {"configuration": {"ingress": {"fqdn": "api.example.invalid"}}}}
        pytest.fail(f"Unexpected command: {args[:3]}")

    az.run.side_effect = run
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = 200
    response.read.return_value = b'{"status":"healthy"}'
    with (
        patch.object(deploy, "Azure", return_value=az),
        patch.object(deploy, "ensure_project", return_value=(project, endpoint)),
        patch.object(deploy, "ensure_deployments"),
        patch.object(deploy, "ensure_monitoring", return_value=insights),
        patch.object(deploy, "ensure_role") as roles,
        patch.object(deploy, "urlopen", return_value=response),
    ):
        assert deploy.deploy(config, reuse_app=existing_app, express=express) == "https://api.example.invalid"
    role_scopes = {(call.args[2], call.args[3]) for call in roles.call_args_list}
    assert (project["id"], "Foundry User") in role_scopes
    assert (insights["id"], "Monitoring Metrics Publisher") in role_scopes
    action = "update" if existing_app else "create"
    command = next(call.args for call in az.run.call_args_list if call.args[:2] == ("containerapp", action))
    assert f"AZURE_AI_PROJECT_ENDPOINT={endpoint}" in command
    assert f"AZURE_TENANT_ID={config['AZURE_TENANT_ID']}" in command
    assert f"API_ENTRA_TENANT_ID={config.get('API_ENTRA_TENANT_ID', config['AZURE_TENANT_ID'])}" in command
    assert "AZURE_AI_PROJECT_NAME=quote-intake" in command
    assert "APPLICATIONINSIGHTS_CONNECTION_STRING=PRIVATE_ROUTING_IDENTIFIER" in command
    if not existing_app:
        assert command[command.index("--registry-identity") + 1] == identity["id"]
        assert command[command.index("--user-assigned") + 1] == identity["id"]
        assert command[command.index("--target-port") + 1] == "8000"
    else:
        assert "--replace-env-vars" in command
    assert "--revision-suffix" not in command and "--traffic-weight" not in command
    assert "PRIVATE_ROUTING_IDENTIFIER" not in capsys.readouterr().out


@pytest.mark.parametrize("express", [False, True])
def test_container_environment_creation_selects_explicit_hosting_mode(express):
    config = sample_config() | {"AZURE_ENVIRONMENT_RESOURCE_GROUP": "rg-environment"}
    environment = {"id": "/synthetic/environment", "properties": {
        "environmentMode": "Express" if express else "WorkloadProfiles",
    }}
    az = Mock()
    az.run.side_effect = [[], environment]
    assert deploy.ensure_container_environment(az, config, express=express) == environment
    create = az.run.call_args.args
    assert create[:3] == ("containerapp", "env", "create")
    assert create[create.index("--resource-group") + 1] == "rg-environment"
    assert create[create.index("--environment-mode") + 1] == ("Express" if express else "WorkloadProfiles")
    assert create[create.index("--logs-destination") + 1] == "none"


@pytest.mark.parametrize(("express", "mode"), [
    (False, "WorkloadProfiles"), (False, "ConsumptionOnly"), (False, None), (True, "Express"),
])
def test_compatible_existing_environment_is_reused_without_modification(express, mode):
    config = sample_config() | {"AZURE_ENVIRONMENT_RESOURCE_GROUP": "rg"}
    environment = {"name": config["AZURE_CONTAINERAPP_ENVIRONMENT"], "id": "/synthetic/environment",
                   "properties": {"environmentMode": mode}}
    az = Mock()
    az.run.return_value = [environment]
    assert deploy.ensure_container_environment(az, config, express=express) == environment
    assert az.run.call_count == 1


@pytest.mark.parametrize(("express", "mode"), [(True, "WorkloadProfiles"), (False, "Express")])
def test_environment_modes_are_not_silently_converted(express, mode):
    config = sample_config() | {"AZURE_ENVIRONMENT_RESOURCE_GROUP": "rg"}
    az = Mock()
    az.run.return_value = [{"name": config["AZURE_CONTAINERAPP_ENVIRONMENT"], "id": "/synthetic/environment",
                           "properties": {"environmentMode": mode}}]
    with pytest.raises(deploy.DeploymentError, match="Express"):
        deploy.ensure_container_environment(az, config, express=express)
    assert az.run.call_count == 1


def test_express_creation_must_return_a_verified_express_mode():
    config = sample_config() | {"AZURE_ENVIRONMENT_RESOURCE_GROUP": "rg"}
    az = Mock()
    az.run.side_effect = [[], {"id": "/synthetic/environment", "properties": {}}]
    with pytest.raises(deploy.DeploymentError, match="mode was not reported"):
        deploy.ensure_container_environment(az, config, express=True)
    assert az.run.call_count == 2


def test_express_plan_is_offline_and_identifies_preview_prerequisite(tmp_path, monkeypatch, capsys):
    path = write_env(tmp_path, sample_config())
    monkeypatch.setattr("sys.argv", ["deploy", "--env-file", str(path), "--express"])
    cloud = Mock(side_effect=AssertionError("No Azure calls in plan mode"))
    monkeypatch.setattr(deploy, "Azure", cloud)
    assert deploy.main() == 0
    assert "Express (preview; containerapp 1.3.0b5 required)" in capsys.readouterr().out
    cloud.assert_not_called()


def test_express_cli_flag_reaches_deployer_and_keeps_update_opt_in(tmp_path, monkeypatch):
    path = write_env(tmp_path, sample_config())
    monkeypatch.setattr("sys.argv", [
        "deploy", "--env-file", str(path), "--express", "--apply", "--update-existing-app",
    ])
    apply = Mock()
    monkeypatch.setattr(deploy, "deploy", apply)
    assert deploy.main() == 0
    assert apply.call_args.kwargs == {"reuse_app": True, "express": True}
