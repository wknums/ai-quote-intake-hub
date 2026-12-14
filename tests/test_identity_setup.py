"""Offline directory/RBAC automation tests; all identifiers are synthetic."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
import json

from dotenv import dotenv_values
import pytest

from scripts import assign_permissions, deploy, entra_setup

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
APP = "33333333-3333-4333-8333-333333333333"
SERVICE = "44444444-4444-4444-8444-444444444444"
USER = "55555555-5555-4555-8555-555555555555"
GROUP = "66666666-6666-4666-8666-666666666666"
MANAGED_PRINCIPAL = "77777777-7777-4777-8777-777777777777"
MANAGED_CLIENT = "88888888-8888-4888-8888-888888888888"
SUBSCRIPTION = "99999999-9999-4999-8999-999999999999"


def application():
    return {"id": APP, "appId": CLIENT, "displayName": "AI Quote Intake API - test",
            "signInAudience": "AzureADMyOrg", "identifierUris": [], "api": None,
            "appRoles": [], "optionalClaims": None}


def configured_application():
    app = application()
    app.update(entra_setup.application_patch(app)[0])
    return app


class Directory:
    def __init__(self):
        self.app = None
        self.principal = None
        self.assignments = []
        self.calls = []
        self.tenant = TENANT

    def run(self, *args):
        if args == ("account", "show"):
            return {"tenantId": self.tenant}
        assert args[0] == "rest"
        method, url = args[args.index("--method") + 1], urlsplit(args[args.index("--url") + 1])
        path = url.path.removeprefix("/v1.0")
        payload = json.loads(args[args.index("--body") + 1]) if "--body" in args else None
        self.calls.append((method, path, payload))
        if path == "/applications":
            if method == "post":
                self.app = application() | payload
                return deepcopy(self.app)
            query = parse_qs(url.query)["$filter"][0]
            expected = f"appId eq '{CLIENT}'" if query.startswith("appId") else f"displayName eq '{self.app['displayName']}'" if self.app else ""
            return {"value": [deepcopy(self.app)] if self.app and query == expected else []}
        if path == f"/applications/{APP}":
            if method == "patch":
                assert not any(key in payload for key in ("passwordCredentials", "keyCredentials", "web", "publicClient"))
                assert all("origin" not in role for role in payload.get("appRoles", []))
                published_scopes = {
                    scope["id"] for scope in (self.app.get("api") or {}).get("oauth2PermissionScopes") or []
                }
                for client in (payload.get("api") or {}).get("preAuthorizedApplications") or []:
                    if not set(client["delegatedPermissionIds"]).issubset(published_scopes):
                        raise deploy.DeploymentError(
                            "InvalidValue: delegatedPermissionIds has a Permission Id "
                            "that cannot be found in the AppPermissions sets"
                        )
                self.app.update(deepcopy(payload))
                return None
            return deepcopy(self.app)
        if path == "/servicePrincipals":
            if method == "post":
                assert payload == {"appId": CLIENT}
                self.principal = {"id": SERVICE, "appId": CLIENT}
                return deepcopy(self.principal)
            return {"value": [deepcopy(self.principal)] if self.principal else []}
        if path == f"/servicePrincipals/{SERVICE}":
            return {"appRoles": deepcopy(self.app["appRoles"])}
        if path == f"/servicePrincipals/{SERVICE}/appRoleAssignedTo":
            if method == "post":
                self.assignments.append(deepcopy(payload))
                return deepcopy(payload)
            return {"value": deepcopy(self.assignments)}
        if path == f"/users/{USER}":
            return {"id": USER}
        if path == f"/groups/{GROUP}":
            return {"id": GROUP, "securityEnabled": True}
        pytest.fail(f"Unexpected Graph request: {method} {path}")


def environment(tmp_path, values):
    path = tmp_path / ".env_test"
    path.write_text("# Keep this comment\n" + "".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    return path


def permission_config():
    return {
        "AZURE_SUBSCRIPTION_ID": SUBSCRIPTION, "AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": CLIENT,
        "AZURE_LOCATION": "swedencentral", "AZURE_RESOURCE_GROUP": "rg-intake", "AZURE_ACR_NAME": "testquoteregistry",
        "AZURE_CONTAINERAPP_ENVIRONMENT": "cae-intake", "AZURE_CONTAINERAPP_NAME": "ca-intake",
        "AZURE_IDENTITY_NAME": "id-intake", "AZURE_AI_ACCOUNT_NAME": "ai-intake", "AZURE_AI_PROJECT_NAME": "quote-intake",
        "AZURE_LOG_ANALYTICS_WORKSPACE_NAME": "log-intake", "AZURE_APPLICATION_INSIGHTS_NAME": "appi-intake",
        "AZURE_AI_RESOURCE_GROUP": "rg-foundry", "AZURE_ACR_RESOURCE_GROUP": "rg-registry",
        "AZURE_MONITOR_RESOURCE_GROUP": "rg-monitor", "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr",
        "MODEL_DEPLOYMENT_NAME": "extract", "AZURE_HOSTED": "false",
    }


def test_entra_setup_creates_verifies_and_saves_ids_then_reuses_without_directory_writes(tmp_path, monkeypatch):
    path = environment(tmp_path, {"AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": "", "MODEL_DEPLOYMENT_NAME": "keep-this"})
    directory = Directory()
    monkeypatch.setattr(entra_setup, "Azure", lambda _config: directory)
    monkeypatch.setattr("sys.argv", ["entra_setup", "--env-file", str(path), "--apply"])
    assert entra_setup.main() == 0
    app = directory.app
    assert app["identifierUris"] == [f"api://{CLIENT}"]
    assert app["api"]["requestedAccessTokenVersion"] == 2
    assert app["api"]["oauth2PermissionScopes"][0]["type"] == "Admin"
    assert app["api"]["preAuthorizedApplications"][0]["appId"] == entra_setup.CLI_CLIENT_ID
    assert app["appRoles"][0]["allowedMemberTypes"] == ["User", "Application"]
    assert app["optionalClaims"]["accessToken"][0]["name"] == "idtyp"
    assert directory.principal["appId"] == CLIENT
    values = dotenv_values(path)
    assert values["API_ENTRA_CLIENT_ID"] == CLIENT and values["AZURE_TENANT_ID"] == TENANT
    assert values["MODEL_DEPLOYMENT_NAME"] == "keep-this"
    assert path.read_text().startswith("# Keep this comment")
    assert not directory.assignments
    directory.calls.clear()
    assert entra_setup.main() == 0
    assert all(method == "get" for method, _, _ in directory.calls)


def test_entra_setup_uses_api_tenant_without_overwriting_hosting_tenant(tmp_path, monkeypatch):
    path = environment(tmp_path, {
        "AZURE_TENANT_ID": SUBSCRIPTION, "API_ENTRA_TENANT_ID": TENANT,
    })
    directory = Directory()
    monkeypatch.setattr(entra_setup, "Azure", lambda _config: directory)
    monkeypatch.setattr("sys.argv", ["entra_setup", "--env-file", str(path), "--apply"])
    assert entra_setup.main() == 0
    values = dotenv_values(path)
    assert values["AZURE_TENANT_ID"] == SUBSCRIPTION
    assert values["API_ENTRA_TENANT_ID"] == TENANT
    assert values["API_ENTRA_CLIENT_ID"] == CLIENT


@pytest.mark.parametrize("existing", ["new", "registration", "scope"])
def test_scope_is_published_before_cli_preauthorization_and_partial_setup_is_reused(existing):
    directory = Directory()
    if existing == "registration":
        directory.app = application()
    elif existing == "scope":
        directory.app = configured_application()
        directory.app["api"]["oauth2PermissionScopes"][0]["id"] = GROUP
        directory.app["api"]["preAuthorizedApplications"] = []
    assert entra_setup.setup(directory, TENANT, None, "AI Quote Intake API - test", [], []) == CLIENT
    patches = [body for method, path, body in directory.calls if method == "patch" and path == f"/applications/{APP}"]
    assert len(patches) == (1 if existing == "scope" else 2)
    if existing != "scope":
        assert not patches[0]["api"].get("preAuthorizedApplications")
    scope_id = directory.app["api"]["oauth2PermissionScopes"][0]["id"]
    assert patches[-1]["api"]["preAuthorizedApplications"] == [
        {"appId": entra_setup.CLI_CLIENT_ID, "delegatedPermissionIds": [scope_id]},
    ]
    if existing == "scope":
        assert scope_id == GROUP
    creates = [path for method, path, _ in directory.calls if method == "post" and path == "/applications"]
    assert len(creates) == (1 if existing == "new" else 0)


def test_failed_preauthorization_keeps_env_unchanged_and_rerun_finishes_existing_app(tmp_path, monkeypatch):
    path = environment(tmp_path, {"AZURE_TENANT_ID": TENANT})
    before = path.read_bytes()
    directory = Directory()
    real_run = directory.run
    fail_preauthorization = True

    def run(*args):
        if "--body" in args and args[args.index("--method") + 1] == "patch":
            payload = json.loads(args[args.index("--body") + 1])
            if fail_preauthorization and (payload.get("api") or {}).get("preAuthorizedApplications"):
                raise deploy.DeploymentError("preauthorization permission denied")
        return real_run(*args)

    monkeypatch.setattr(directory, "run", run)
    monkeypatch.setattr(entra_setup, "Azure", lambda _config: directory)
    monkeypatch.setattr("sys.argv", ["entra_setup", "--env-file", str(path), "--apply"])
    assert entra_setup.main() == 1
    scope_id = directory.app["api"]["oauth2PermissionScopes"][0]["id"]
    assert not directory.app["api"].get("preAuthorizedApplications")
    assert path.read_bytes() == before
    fail_preauthorization = False
    assert entra_setup.main() == 0
    assert dotenv_values(path)["API_ENTRA_CLIENT_ID"] == CLIENT
    assert directory.app["api"]["oauth2PermissionScopes"][0]["id"] == scope_id
    assert sum(method == "post" and target == "/applications" for method, target, _ in directory.calls) == 1


def test_existing_registration_preserves_unrelated_settings_and_strips_readonly_role_origin():
    directory = Directory()
    directory.app = application() | {
        "identifierUris": ["api://existing-uri"],
        "api": {"requestedAccessTokenVersion": 1, "acceptMappedClaims": False,
                "oauth2PermissionScopes": [{"id": GROUP, "value": "other", "type": "Admin", "isEnabled": True}],
                "preAuthorizedApplications": [{"appId": entra_setup.CLI_CLIENT_ID, "delegatedPermissionIds": [GROUP]}]},
        "appRoles": [{"id": USER, "value": "Other.Role", "allowedMemberTypes": ["User"], "origin": "Application", "isEnabled": True}],
        "optionalClaims": {"idToken": [{"name": "email"}], "accessToken": [{"name": "acct"}]},
    }
    original = deepcopy(directory.app)
    assert entra_setup.setup(directory, TENANT, CLIENT, "ignored", [], []) == CLIENT
    app = directory.app
    assert app["api"]["oauth2PermissionScopes"][0] == original["api"]["oauth2PermissionScopes"][0]
    assert GROUP in app["api"]["preAuthorizedApplications"][0]["delegatedPermissionIds"]
    assert app["appRoles"][0]["id"] == USER and app["appRoles"][0]["value"] == "Other.Role"
    assert app["optionalClaims"]["idToken"] == original["optionalClaims"]["idToken"]
    assert app["optionalClaims"]["accessToken"][0] == {"name": "acct"}
    assert app["identifierUris"][0] == "api://existing-uri"
    assert app["api"]["acceptMappedClaims"] is False


@pytest.mark.parametrize("invalid", ["tenant", "scope", "role"])
def test_incompatible_existing_registration_is_not_silently_reconfigured(invalid):
    directory = Directory()
    directory.app = configured_application()
    if invalid == "tenant":
        directory.app["signInAudience"] = "AzureADMultipleOrgs"
    elif invalid == "scope":
        directory.app["api"]["oauth2PermissionScopes"][0]["type"] = "User"
    else:
        directory.app["appRoles"][0]["allowedMemberTypes"] = ["User"]
    with pytest.raises(entra_setup.SetupError, match="review"):
        entra_setup.setup(directory, TENANT, CLIENT, "ignored", [], [])
    assert all(method == "get" for method, _, _ in directory.calls)


def test_only_explicit_users_and_security_groups_receive_api_roles_and_retries_do_not_duplicate():
    directory = Directory()
    entra_setup.setup(directory, TENANT, None, "AI Quote Intake API - test", [USER, USER], [GROUP])
    assert {item["principalId"] for item in directory.assignments} == {USER, GROUP}
    assert all(item["resourceId"] == SERVICE for item in directory.assignments)
    assert len(directory.assignments) == 2
    directory.calls.clear()
    entra_setup.setup(directory, TENANT, CLIENT, "ignored", [USER], [GROUP])
    assert all(method == "get" for method, _, _ in directory.calls)


def test_wrong_tenant_ambiguous_names_and_permission_errors_do_not_create_replacements():
    directory = Directory()
    directory.tenant = SUBSCRIPTION
    with pytest.raises(entra_setup.SetupError, match="tenant differs"):
        entra_setup.setup(directory, TENANT, None, "name", [], [])
    assert not directory.calls
    az = Mock()
    az.run.side_effect = [{"tenantId": TENANT}, {"value": [application(), application()]}]
    with pytest.raises(entra_setup.SetupError, match="Multiple"):
        entra_setup.setup(az, TENANT, None, "name", [], [])
    assert az.run.call_count == 2
    az.run.reset_mock()
    az.run.side_effect = [{"tenantId": TENANT}, deploy.DeploymentError("permission denied")]
    with pytest.raises(deploy.DeploymentError, match="permission"):
        entra_setup.setup(az, TENANT, None, "name", [], [])
    assert az.run.call_count == 2


def test_graph_rejects_foreign_continuation_urls():
    az = Mock()
    az.run.return_value = {"value": [], "@odata.nextLink": "https://external.invalid/steal-token"}
    with pytest.raises(entra_setup.SetupError, match="continuation"):
        entra_setup.graph_list(az, "/applications")
    assert az.run.call_count == 1


def test_configured_missing_application_is_not_replaced():
    directory = Directory()
    with pytest.raises(entra_setup.SetupError, match="no replacement"):
        entra_setup.setup(directory, TENANT, CLIENT, "ignored", [], [])
    assert all(method == "get" for method, _, _ in directory.calls)


def test_env_save_failure_is_reported_instead_of_claiming_success(tmp_path, monkeypatch, capsys):
    path = environment(tmp_path, {"AZURE_TENANT_ID": TENANT})
    before = path.read_bytes()
    directory = Directory()
    monkeypatch.setattr(entra_setup, "Azure", lambda _config: directory)
    monkeypatch.setattr(entra_setup, "set_key", lambda *_args, **_kwargs: (None, None, None))
    monkeypatch.setattr("sys.argv", ["entra_setup", "--env-file", str(path), "--apply"])
    assert entra_setup.main() == 1
    assert "Could not save" in capsys.readouterr().err
    assert path.read_bytes() == before


@pytest.mark.parametrize("module", [entra_setup, assign_permissions])
def test_scripts_without_apply_make_no_cloud_calls_or_file_changes(module, tmp_path, monkeypatch):
    path = environment(tmp_path, permission_config())
    before = path.read_bytes()
    monkeypatch.setattr("sys.argv", [module.__name__, "--env-file", str(path)])
    cloud = Mock(side_effect=AssertionError("No Azure calls in offline plan"))
    monkeypatch.setattr(module, "Azure", cloud)
    assert module.main() == 0
    assert path.read_bytes() == before
    cloud.assert_not_called()


class PermissionDirectory(Directory):
    def __init__(self):
        super().__init__()
        self.app, self.principal = configured_application(), {"id": SERVICE, "appId": CLIENT}
        root = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/"
        self.identity_id = root + "rg-intake/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-intake"
        self.account_id = root + "rg-foundry/providers/Microsoft.CognitiveServices/accounts/ai-intake"
        self.project_id = self.account_id + "/projects/quote-intake"
        self.acr_id = root + "rg-registry/providers/Microsoft.ContainerRegistry/registries/testquoteregistry"
        self.insights_id = root + "rg-monitor/providers/Microsoft.Insights/components/appi-intake"
        self.resources = {
            self.identity_id: {"properties": {"principalId": MANAGED_PRINCIPAL, "clientId": MANAGED_CLIENT}},
            self.account_id: {"kind": "AIServices", "properties": {"allowProjectManagement": True}},
            self.project_id: {"properties": {"provisioningState": "Succeeded"}},
            self.acr_id: {"properties": {}},
            self.insights_id: {"properties": {"DisableLocalAuth": True}},
        }
        self.azure_assignments = []
        self.fail_resource = False

    def run(self, *args):
        if args[:2] == ("resource", "show"):
            if self.fail_resource:
                raise deploy.DeploymentError("resource permission denied")
            resource_id = args[args.index("--ids") + 1]
            return {"id": resource_id, **deepcopy(self.resources[resource_id])}
        if args[:3] == ("ad", "signed-in-user", "show"):
            return USER
        if args[:3] == ("role", "assignment", "list"):
            if "--all" in args and "--scope" in args:
                raise deploy.DeploymentError("group or scope are not required when --all is used")
            scope = args[args.index("--scope") + 1]
            return [item for item in self.azure_assignments if item["scope"] == scope]
        if args[:3] == ("role", "assignment", "create"):
            self.azure_assignments.append({
                "scope": args[args.index("--scope") + 1],
                "principalId": args[args.index("--assignee-object-id") + 1],
                "principalType": args[args.index("--assignee-principal-type") + 1],
                "roleDefinitionName": args[args.index("--role") + 1],
            })
            return {}
        return super().run(*args)


def test_permissions_script_grants_only_required_scoped_roles_and_saves_identity(tmp_path, monkeypatch):
    path = environment(tmp_path, permission_config())
    directory = PermissionDirectory()
    monkeypatch.setattr(assign_permissions, "Azure", lambda _config: directory)
    monkeypatch.setattr("sys.argv", ["assign_permissions", "--env-file", str(path), "--apply"])
    assert assign_permissions.main() == 0
    expected_user = {
        (directory.account_id, "Cognitive Services User"),
        (directory.account_id, "Cognitive Services OpenAI User"),
        (directory.project_id, "Foundry User"),
    }
    user_roles = {(item["scope"], item["roleDefinitionName"]) for item in directory.azure_assignments if item["principalId"] == USER}
    managed_roles = {(item["scope"], item["roleDefinitionName"]) for item in directory.azure_assignments if item["principalId"] == MANAGED_PRINCIPAL}
    assert user_roles == expected_user
    assert managed_roles == expected_user | {
        (directory.acr_id, "AcrPull"), (directory.insights_id, "Monitoring Metrics Publisher"),
    }
    assert all(item["principalType"] == ("User" if item["principalId"] == USER else "ServicePrincipal")
               for item in directory.azure_assignments)
    assert [item["principalId"] for item in directory.assignments] == [USER]
    assert dotenv_values(path)["AZURE_CLIENT_ID"] == MANAGED_CLIENT
    assert dotenv_values(path)["AZURE_HOSTED"] == "false"
    assert assign_permissions.main() == 0
    assert len(directory.azure_assignments) == 8 and len(directory.assignments) == 1


def test_permissions_preflight_failure_and_stale_identity_leave_grants_and_env_untouched(tmp_path, monkeypatch):
    for stale_identity in (False, True):
        values = permission_config() | ({"AZURE_CLIENT_ID": CLIENT} if stale_identity else {})
        path = environment(tmp_path, values)
        before = path.read_bytes()
        directory = PermissionDirectory()
        directory.fail_resource = not stale_identity
        monkeypatch.setattr(assign_permissions, "Azure", lambda _config: directory)
        monkeypatch.setattr("sys.argv", ["assign_permissions", "--env-file", str(path), "--apply"])
        assert assign_permissions.main() == 1
        assert not directory.azure_assignments and not directory.assignments
        assert path.read_bytes() == before


def test_split_tenant_permissions_require_runtime_only_and_never_query_foreign_directory():
    config = permission_config() | {"API_ENTRA_TENANT_ID": SUBSCRIPTION}
    directory = PermissionDirectory()
    with pytest.raises(entra_setup.SetupError, match="runtime-only"):
        assign_permissions.grant(directory, config)
    assert not directory.calls and not directory.azure_assignments
    assert assign_permissions.grant(directory, config, runtime_only=True) == MANAGED_CLIENT
    assert not directory.calls and not directory.assignments
    assert len(directory.azure_assignments) == 5
    assert {item["principalId"] for item in directory.azure_assignments} == {MANAGED_PRINCIPAL}


def test_azure_transport_supports_directory_only_login_without_subscription():
    with patch.object(deploy.shutil, "which", return_value="az"), patch.object(deploy.subprocess, "run") as run:
        run.return_value = Mock(returncode=0, stdout=json.dumps({"tenantId": TENANT}))
        assert deploy.Azure({}).run("account", "show") == {"tenantId": TENANT}
        assert "--subscription" not in run.call_args.args[0]
