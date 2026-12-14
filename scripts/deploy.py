"""Explicit opt-in Azure deployment using CLI login and managed identity only."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.request import urlopen

from dotenv import dotenv_values

from api.config import ConfigurationError, validate_project_endpoint

ROOT = Path(__file__).resolve().parents[1]
RESOURCE_API = "2024-10-01"
PROJECT_RESOURCE_API = "2025-06-01"
INSIGHTS_API = "2020-02-02"
REQUIRED = (
    "AZURE_SUBSCRIPTION_ID", "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID",
    "AZURE_LOCATION", "AZURE_RESOURCE_GROUP", "AZURE_ACR_NAME",
    "AZURE_CONTAINERAPP_ENVIRONMENT", "AZURE_CONTAINERAPP_NAME",
    "AZURE_IDENTITY_NAME", "AZURE_AI_ACCOUNT_NAME",
    "AZURE_AI_PROJECT_NAME", "AZURE_LOG_ANALYTICS_WORKSPACE_NAME", "AZURE_APPLICATION_INSIGHTS_NAME",
    "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME",
)


class DeploymentError(RuntimeError):
    """A deployment step failed; no alternate authentication is attempted."""


def load_environment_values(path: Path) -> dict[str, str]:
    if not path.is_file() or not path.name.startswith(".env_"):
        raise DeploymentError("Supply an existing private .env_<environment> file")
    values = dotenv_values(path, interpolate=False)
    if any(re.search(r"secret|password|api.?key|access.?token|connection.?string", k, re.I) for k in values):
        raise DeploymentError("Credential settings are not supported in environment files")
    return {k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()}


def load_config(path: Path) -> dict[str, str]:
    config = load_environment_values(path)
    missing = [k for k in REQUIRED if not config.get(k)]
    if missing:
        raise DeploymentError("Fill required settings: " + ", ".join(missing))
    for key in ("AZURE_SUBSCRIPTION_ID", "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID"):
        try:
            uuid.UUID(config[key])
        except ValueError as exc:
            raise DeploymentError(f"{key} must be a UUID") from exc
    config["API_ENTRA_TENANT_ID"] = config.get("API_ENTRA_TENANT_ID", config["AZURE_TENANT_ID"])
    try:
        config["API_ENTRA_TENANT_ID"] = str(uuid.UUID(config["API_ENTRA_TENANT_ID"]))
    except ValueError as exc:
        raise DeploymentError("API_ENTRA_TENANT_ID must be a UUID") from exc
    for key in REQUIRED[3:]:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", config[key]):
            raise DeploymentError(f"Invalid name in {key}")
    if not re.fullmatch(r"[a-zA-Z0-9]{5,50}", config["AZURE_ACR_NAME"]):
        raise DeploymentError("AZURE_ACR_NAME must be 5-50 letters/digits")
    if not 2 <= len(config["AZURE_AI_PROJECT_NAME"]) <= 64:
        raise DeploymentError("AZURE_AI_PROJECT_NAME must be 2..64 characters")
    for key in (
        "AZURE_ACR_RESOURCE_GROUP", "AZURE_ENVIRONMENT_RESOURCE_GROUP",
        "AZURE_AI_RESOURCE_GROUP", "AZURE_MONITOR_RESOURCE_GROUP",
    ):
        config[key] = config.get(key, config["AZURE_RESOURCE_GROUP"])
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", config[key]):
            raise DeploymentError(f"Invalid resource group in {key}")
    return config


def arm_list(az: "Azure", url: str) -> list[dict]:
    resources = []
    page = url
    while page:
        if not page.startswith(url.split("?")[0] + "?"):
            raise DeploymentError("Unexpected resource-list continuation URL")
        response = az.run("rest", "--method", "get", "--url", page)
        if not isinstance(response, dict) or not isinstance(response.get("value"), list):
            raise DeploymentError("Azure returned an invalid resource list")
        resources.extend(response["value"])
        page = response.get("nextLink")
    return resources


def wait_for_project(az: "Azure", resource_id: str) -> dict:
    for attempt in range(31):
        project = az.run(
            "rest", "--method", "get", "--url",
            f"https://management.azure.com{resource_id}?api-version={PROJECT_RESOURCE_API}",
        )
        if not isinstance(project, dict) or not isinstance(project.get("properties"), dict):
            raise DeploymentError("Azure returned an invalid Foundry project")
        state = project["properties"].get("provisioningState")
        if state == "Succeeded":
            return project
        if state in {"Failed", "Canceled", "Deleted", "Deleting"}:
            raise DeploymentError(f"Foundry project is {state}; inspect it before rerunning")
        if attempt < 30:
            time.sleep(10)
    raise DeploymentError("Foundry project did not become ready; inspect provisioning before rerunning")


def ensure_project(az: "Azure", account: dict, config: dict[str, str]) -> tuple[dict, str]:
    if account.get("kind") != "AIServices" or account["properties"].get("allowProjectManagement") is not True:
        raise DeploymentError(
            "Use a Foundry AIServices account with allowProjectManagement=true. "
            "Existing OpenAI-only/shared accounts are not upgraded automatically."
        )
    base = f"https://management.azure.com{account['id']}/projects"
    project = named(arm_list(az, f"{base}?api-version={PROJECT_RESOURCE_API}"), config["AZURE_AI_PROJECT_NAME"])
    if project is None:
        project_id = account["id"] + "/projects/" + config["AZURE_AI_PROJECT_NAME"]
        az.run(
            "rest", "--method", "put", "--url", f"https://management.azure.com{project_id}?api-version={PROJECT_RESOURCE_API}",
            "--body", json.dumps({
                "location": account["location"], "identity": {"type": "SystemAssigned"},
                "properties": {"displayName": config["AZURE_AI_PROJECT_NAME"]},
            }),
        )
    else:
        project_id = project["id"]
    project = wait_for_project(az, project_id)
    candidates = {
        value.rstrip("/") for value in project["properties"].get("endpoints", {}).values()
        if isinstance(value, str) and "/api/projects/" in value
    }
    if len(candidates) != 1:
        raise DeploymentError("Foundry project did not return one unambiguous project endpoint")
    endpoint = candidates.pop()
    try:
        validate_project_endpoint(endpoint, account["properties"]["endpoint"].rstrip("/"), config["AZURE_AI_PROJECT_NAME"])
    except ConfigurationError as exc:
        raise DeploymentError(str(exc)) from exc
    if config.get("AZURE_AI_PROJECT_ENDPOINT", "").rstrip("/") not in ("", endpoint):
        raise DeploymentError("Configured project endpoint differs from the selected Foundry project")
    return project, endpoint


def ensure_monitoring(az: "Azure", config: dict[str, str]) -> dict:
    group = config["AZURE_MONITOR_RESOURCE_GROUP"]
    workspace_name = config["AZURE_LOG_ANALYTICS_WORKSPACE_NAME"]
    workspaces = az.run("monitor", "log-analytics", "workspace", "list", "--resource-group", group)
    if not isinstance(workspaces, list):
        raise DeploymentError("Azure returned an invalid Log Analytics workspace list")
    workspace = named(workspaces, workspace_name)
    if workspace is None:
        workspace = az.run(
            "monitor", "log-analytics", "workspace", "create",
            "--resource-group", group, "--workspace-name", workspace_name,
            "--location", config["AZURE_LOCATION"], "--sku", "PerGB2018", "--retention-time", "30",
        )
    if not isinstance(workspace, dict):
        raise DeploymentError("Azure did not return the selected Log Analytics workspace")
    base = (
        f"https://management.azure.com/subscriptions/{config['AZURE_SUBSCRIPTION_ID']}"
        f"/resourceGroups/{group}/providers/Microsoft.Insights/components"
    )
    insights = named(arm_list(az, f"{base}?api-version={INSIGHTS_API}"), config["AZURE_APPLICATION_INSIGHTS_NAME"])
    if insights is None:
        insights = az.run(
            "rest", "--method", "put", "--url",
            f"{base}/{config['AZURE_APPLICATION_INSIGHTS_NAME']}?api-version={INSIGHTS_API}",
            "--body", json.dumps({
                "location": config["AZURE_LOCATION"], "kind": "web",
                "properties": {
                    "Application_Type": "web", "WorkspaceResourceId": workspace["id"],
                    "IngestionMode": "LogAnalytics", "DisableLocalAuth": True,
                },
            }),
        )
    if not isinstance(insights, dict) or not isinstance(insights.get("properties"), dict):
        raise DeploymentError("Azure did not return the selected Application Insights resource")
    if insights["properties"].get("WorkspaceResourceId", "").lower() != workspace["id"].lower():
        raise DeploymentError("Existing Application Insights uses another Log Analytics workspace")
    if insights["properties"].get("DisableLocalAuth") is not True:
        raise DeploymentError("Application Insights must disable local authentication; review it before reuse")
    if not insights["properties"].get("ConnectionString"):
        raise DeploymentError("Application Insights did not return its telemetry routing connection string")
    return insights


class Azure:
    def __init__(self, config: dict[str, str]):
        executable = shutil.which("az")
        if not executable:
            raise DeploymentError("Azure CLI is missing. Install it and run az login first")
        self.executable = executable
        self.command = [executable]
        self.installer_environment: dict[str, str] = {}
        if sys.platform == "win32" and Path(executable).suffix.lower() in {".cmd", ".bat"}:
            cli_python = Path(executable).resolve().parent.parent / "python.exe"
            if not cli_python.is_file():
                raise DeploymentError(
                    "Cannot locate the Windows Azure CLI Python runtime beside its launcher directory. "
                    "Repair the Azure CLI installation; batch-file execution is not safe for encoded query URLs."
                )
            # Match az.cmd's isolated interpreter without cmd.exe expanding &, %, or other arguments.
            self.command = [str(cli_python), "-I", "-B", "-m", "azure.cli"]
            if Path(executable).parent.name.lower() == "wbin":
                self.installer_environment["AZ_INSTALLER"] = "MSI"
        self.subscription = config.get("AZURE_SUBSCRIPTION_ID")

    def run(self, *args: str):
        body_path = None
        command = list(args)
        if "--body" in command:
            index = command.index("--body") + 1
            # @file avoids Windows batch-shell JSON quoting changes.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as body:
                body.write(command[index])
                body_path = Path(body.name)
            command[index] = "@" + str(body_path)
        try:
            return self._run(command)
        finally:
            if body_path is not None:
                body_path.unlink(missing_ok=True)

    def _run(self, args: list[str]):
        operation = args[:next((i for i, arg in enumerate(args) if arg.startswith("-")), len(args))]
        read_only = bool(operation) and (
            operation[-1] in {"list", "show"}
            or (operation == ["rest"] and "--method" in args
                and args[args.index("--method") + 1].lower() == "get")
        )
        # Entra directory commands are tenant-scoped and reject --subscription.
        subscription = ["--subscription", self.subscription] if self.subscription and args[:1] != ["ad"] else []
        for attempt in range(4):
            result = subprocess.run(
                [*self.command, *args, *subscription, "--only-show-errors", "--output", "json"],
                cwd=ROOT, capture_output=True, text=True, check=False,
                env=os.environ | self.installer_environment if self.installer_environment else None,
            )
            if not result.returncode:
                break
            # Azure may put identifiers in errors. Keep diagnostics local, out of source.
            print(result.stderr, file=sys.stderr)
            transient_read = read_only and re.search(
                r"\b(?:Service\s*Unavailable|Bad\s*Gateway|Gateway\s*Timeout|Too\s*Many\s*Requests)\b"
                r"|\b(?:status(?:\s+code)?|HTTP)\s*[:=]?\s*(?:429|502|503|504)\b",
                result.stderr, re.IGNORECASE,
            )
            if not transient_read:
                raise DeploymentError("Azure command failed: " + " ".join(args[:3]))
            if attempt == 3:
                raise DeploymentError(
                    "Azure read failed after 4 attempts: " + " ".join(operation)
                    + ". The Azure service is still unavailable or throttled; retry later."
                )
            delay = 5 * 2 ** attempt
            print(f"Transient Azure read failure; retrying in {delay}s ({attempt + 1}/3 retries).", file=sys.stderr)
            time.sleep(delay)
        try:
            return json.loads(result.stdout) if result.stdout.strip() else None
        except json.JSONDecodeError as exc:
            raise DeploymentError("Azure CLI returned unexpected output") from exc


def named(items: list[dict], name: str) -> dict | None:
    return next((item for item in items if item["name"].casefold() == name.casefold()), None)


def inference_role_scopes(account_id: str, project_id: str) -> tuple[tuple[str, str], ...]:
    return (
        (account_id, "Cognitive Services User"),
        (account_id, "Cognitive Services OpenAI User"),
        (project_id, "Foundry User"),
    )


def runtime_role_scopes(acr_id: str, account_id: str, project_id: str, insights_id: str) -> tuple[tuple[str, str], ...]:
    return ((acr_id, "AcrPull"), *inference_role_scopes(account_id, project_id),
            (insights_id, "Monitoring Metrics Publisher"))


def ensure_role(az: Azure, principal: str, scope: str, role: str, *, principal_type: str = "ServicePrincipal") -> None:
    assignments = az.run("role", "assignment", "list", "--scope", scope)
    if any(a.get("principalId", "").lower() == principal.lower() and a.get("roleDefinitionName") == role
           for a in assignments):
        return
    assignment_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{scope.lower()}/{principal.lower()}/{role}"))
    az.run(
        "role", "assignment", "create", "--name", assignment_id,
        "--assignee-object-id", principal, "--assignee-principal-type", principal_type,
        "--role", role, "--scope", scope,
    )


def choose_model(catalog: list[dict], config: dict[str, str], prefix: str) -> dict:
    name = config.get(f"{prefix}_MODEL_NAME", "mistral-document-ai-2505" if prefix == "OCR" else "gpt-4.1")
    version = config.get(f"{prefix}_MODEL_VERSION")
    sku = config.get(f"{prefix}_MODEL_SKU", "GlobalStandard")
    models = [model for model in catalog if model.get("name", "").casefold() == name.casefold()]
    if not models:
        raise DeploymentError(
            f"{prefix}_MODEL_NAME={name!r} is not listed in the configured account's model catalog. "
            f"Requested version={version or '<default>'!r}, SKU={sku!r}. "
            "Check the target Foundry account and availability for new deployments. "
            "An existing model endpoint can work without being available for new deployment; "
            "reuse an existing deployment by its exact deployment name where applicable."
        )
    candidates = [
        model for model in models
        if (not version or model.get("version") == version)
        and model.get("lifecycleStatus") not in {"Deprecated", "Deprecating"}
        and any(s.get("name") == sku for s in model.get("skus", []))
    ]
    defaults = [m for m in candidates if m.get("isDefaultVersion")]
    selected = candidates[0] if len(candidates) == 1 else defaults[0] if len(defaults) == 1 else None
    if selected is None:
        raise DeploymentError(
            f"No unambiguous supported {prefix} model/version/SKU. "
            "Check the account model catalog, region, marketplace terms and quota; "
            f"set {prefix}_MODEL_NAME/VERSION/SKU explicitly, then retry."
        )
    try:
        capacity = int(config.get(f"{prefix}_MODEL_CAPACITY", "1" if prefix == "OCR" else "10"))
    except ValueError as exc:
        raise DeploymentError(f"{prefix}_MODEL_CAPACITY must be a positive integer") from exc
    limits = next(s.get("capacity", {}) for s in selected["skus"] if s["name"] == sku)
    minimum, maximum = limits.get("minimum", 1), limits.get("maximum")
    if (capacity < minimum or (maximum is not None and capacity > maximum)
            or (capacity - minimum) % limits.get("step", 1)
            or (limits.get("allowedValues") and capacity not in limits["allowedValues"])):
        raise DeploymentError(f"{prefix}_MODEL_CAPACITY is outside the catalog's supported range")
    return {
        "sku": {"name": sku, "capacity": capacity},
        "properties": {"model": {k: selected[k] for k in ("format", "name", "version")}},
    }


def ensure_deployments(az: Azure, account: dict, config: dict[str, str]) -> None:
    base = "https://management.azure.com" + account["id"]
    deployments = az.run(
        "cognitiveservices", "account", "deployment", "list",
        "--resource-group", config["AZURE_AI_RESOURCE_GROUP"], "--name", config["AZURE_AI_ACCOUNT_NAME"],
    )
    missing = [
        (prefix, config[key]) for prefix, key in
        (("OCR", "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME"), ("TEXT", "MODEL_DEPLOYMENT_NAME"))
        if named(deployments, config[key]) is None
    ]
    catalog, page = [], f"{base}/models?api-version={RESOURCE_API}" if missing else None
    while page:
        if not page.startswith(base + "/models?"):
            raise DeploymentError("Unexpected model catalog continuation URL")
        response = az.run("rest", "--method", "get", "--url", page)
        catalog.extend(response["value"])
        page = response.get("nextLink")
    for prefix, name in missing:
        body = choose_model(catalog, config, prefix)
        az.run("rest", "--method", "put", "--url",
               f"{base}/deployments/{name}?api-version={RESOURCE_API}", "--body", json.dumps(body))
    for key in ("MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME"):
        name = config[key]
        current = named(deployments, name)
        for attempt in range(31):
            state = (current or {}).get("properties", {}).get("provisioningState")
            if state == "Succeeded":
                break
            if state in {"Failed", "Canceled", "Deleted"}:
                raise DeploymentError(f"Model deployment {name} is {state}; inspect it before rerunning")
            if attempt == 30:
                raise DeploymentError(f"Model deployment {name} is not ready; inspect provisioning before rerunning")
            if attempt:
                time.sleep(10)
            current = az.run(
                "cognitiveservices", "account", "deployment", "show",
                "--resource-group", config["AZURE_AI_RESOURCE_GROUP"],
                "--name", config["AZURE_AI_ACCOUNT_NAME"], "--deployment-name", name,
            )


def ensure_container_environment(az: Azure, config: dict[str, str], *, express: bool = False) -> dict:
    group, name = config["AZURE_ENVIRONMENT_RESOURCE_GROUP"], config["AZURE_CONTAINERAPP_ENVIRONMENT"]
    environments = az.run("containerapp", "env", "list", "--resource-group", group)
    if not isinstance(environments, list):
        raise DeploymentError("Azure returned an invalid Container Apps environment list")
    environment = named(environments, name)
    if environment is None:
        environment = az.run(
            "containerapp", "env", "create", "--resource-group", group, "--name", name,
            "--location", config["AZURE_LOCATION"], "--logs-destination", "none",
            "--environment-mode", "Express" if express else "WorkloadProfiles",
        )
    if not isinstance(environment, dict) or not isinstance(environment.get("id"), str):
        raise DeploymentError("Azure did not return the selected Container Apps environment")
    properties = environment.get("properties") or {}
    if not isinstance(properties, dict):
        raise DeploymentError("Container Apps environment properties are invalid")
    mode = properties.get("environmentMode") or environment.get("kind")
    is_express = isinstance(mode, str) and mode.casefold() == "express"
    if express and not is_express:
        raise DeploymentError(
            "Selected Container Apps environment is not Express or its mode was not reported. "
            "Use containerapp extension 1.3.0b5 and a new Express environment name; "
            "the script never converts existing environments."
        )
    if is_express and not express:
        raise DeploymentError("Selected Container Apps environment is Express; opt in explicitly with --express")
    return environment


def deploy(config: dict[str, str], *, reuse_app: bool = False, express: bool = False) -> str:
    az = Azure(config)
    account_context = az.run("account", "show")
    if account_context["tenantId"].lower() != config["AZURE_TENANT_ID"].lower():
        raise DeploymentError("Subscription tenant differs from AZURE_TENANT_ID")
    # Read before creating anything; a permission failure is never treated as absence.
    groups = az.run("group", "list")
    for group in dict.fromkeys(config[k] for k in (
        "AZURE_RESOURCE_GROUP", "AZURE_ACR_RESOURCE_GROUP",
        "AZURE_ENVIRONMENT_RESOURCE_GROUP", "AZURE_AI_RESOURCE_GROUP", "AZURE_MONITOR_RESOURCE_GROUP",
    )):
        if named(groups, group) is None:
            az.run("group", "create", "--name", group, "--location", config["AZURE_LOCATION"])
    rg = config["AZURE_RESOURCE_GROUP"]
    app_name = config["AZURE_CONTAINERAPP_NAME"]
    app = named(az.run("containerapp", "list", "--resource-group", rg), app_name)
    if app and not reuse_app:
        raise DeploymentError("Container app exists. Review it, then use --update-existing-app explicitly")
    provider = az.run("provider", "show", "--namespace", "Microsoft.CognitiveServices")
    if provider["registrationState"] != "Registered":
        raise DeploymentError("Ask your administrator to register Microsoft.CognitiveServices")
    ai_rg = config["AZURE_AI_RESOURCE_GROUP"]
    ai_name = config["AZURE_AI_ACCOUNT_NAME"]
    ai = named(az.run("cognitiveservices", "account", "list", "--resource-group", ai_rg), ai_name)
    if ai is None:
        ai = az.run(
            "cognitiveservices", "account", "create", "--name", ai_name, "--resource-group", ai_rg,
            "--location", config["AZURE_LOCATION"], "--kind", "AIServices", "--sku", "S0",
            "--custom-domain", ai_name, "--allow-project-management", "true", "--assign-identity", "--yes",
        )
        az.run("resource", "update", "--ids", ai["id"],
               "--set", "properties.disableLocalAuth=true")
    ai = az.run(
        "rest", "--method", "get", "--url",
        f"https://management.azure.com{ai['id']}?api-version={PROJECT_RESOURCE_API}",
    )
    if not isinstance(ai, dict):
        raise DeploymentError("Foundry account lookup returned an invalid response")
    project, project_endpoint = ensure_project(az, ai, config)
    endpoint = ai["properties"]["endpoint"].rstrip("/")
    configured_endpoint = config.get("MISTRAL_DOCUMENT_AI_ENDPOINT", "").rstrip("/")
    if configured_endpoint and configured_endpoint != endpoint:
        raise DeploymentError("Configured AI endpoint differs from the selected account")
    ensure_deployments(az, ai, config)
    insights = ensure_monitoring(az, config)
    acr_rg, acr_name = config["AZURE_ACR_RESOURCE_GROUP"], config["AZURE_ACR_NAME"]
    acr = named(az.run("acr", "list", "--resource-group", acr_rg), acr_name)
    if acr is None:
        acr = az.run("acr", "create", "--resource-group", acr_rg, "--name", acr_name,
                     "--location", config["AZURE_LOCATION"], "--sku", "Basic", "--admin-enabled", "false")
    if acr.get("adminUserEnabled"):
        raise DeploymentError("Existing ACR has admin credentials enabled; disable them after reviewing other users")
    if acr.get("roleAssignmentMode", "").lower() == "abacrepositorypermissions":
        raise DeploymentError("ABAC-enabled ACR requires scoped repository/Tasks permissions; use an RBAC registry")
    arm_auth = az.run("acr", "config", "authentication-as-arm", "show", "--registry", acr_name)
    if arm_auth.get("status", "").lower() != "enabled":
        raise DeploymentError("Enable ACR authentication-as-arm after reviewing the registry policy")
    identity_name = config["AZURE_IDENTITY_NAME"]
    identity = named(az.run("identity", "list", "--resource-group", rg), identity_name)
    if identity is None:
        identity = az.run("identity", "create", "--resource-group", rg, "--name", identity_name,
                          "--location", config["AZURE_LOCATION"])
    for scope, role in runtime_role_scopes(acr["id"], ai["id"], project["id"], insights["id"]):
        ensure_role(az, identity["principalId"], scope, role)
    environment = ensure_container_environment(az, config, express=express)
    tag = "build-" + uuid.uuid4().hex[:12]
    image = f"{acr['loginServer']}/quote-intake-api:{tag}"
    az.run("acr", "build", "--registry", acr_name, "--resource-group", acr_rg,
           "--image", f"quote-intake-api:{tag}", "--no-logs",
           "--file", str(Path("api") / "Dockerfile"), str(ROOT))
    variables = [
        "AZURE_HOSTED=true", f"AZURE_TENANT_ID={config['AZURE_TENANT_ID']}",
        f"API_ENTRA_TENANT_ID={config.get('API_ENTRA_TENANT_ID', config['AZURE_TENANT_ID'])}",
        f"API_ENTRA_CLIENT_ID={config['API_ENTRA_CLIENT_ID']}",
        f"AZURE_CLIENT_ID={identity['clientId']}", f"MISTRAL_DOCUMENT_AI_ENDPOINT={endpoint}",
        f"MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME={config['MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME']}",
        f"MODEL_DEPLOYMENT_NAME={config['MODEL_DEPLOYMENT_NAME']}",
        f"AZURE_AI_PROJECT_NAME={config['AZURE_AI_PROJECT_NAME']}",
        f"AZURE_AI_PROJECT_ENDPOINT={project_endpoint}",
        f"APPLICATIONINSIGHTS_CONNECTION_STRING={insights['properties']['ConnectionString']}",
    ]
    if app:
        existing_environment = app["properties"].get("environmentId") or app["properties"].get("managedEnvironmentId", "")
        if existing_environment.lower() != environment["id"].lower():
            raise DeploymentError("Existing app uses another environment; refusing to move it")
        az.run("containerapp", "identity", "assign", "--name", app_name, "--resource-group", rg,
               "--user-assigned", identity["id"])
        az.run("containerapp", "registry", "set", "--name", app_name, "--resource-group", rg,
               "--server", acr["loginServer"], "--identity", identity["id"])
        deployed = az.run("containerapp", "update", "--name", app_name, "--resource-group", rg,
                          "--image", image, "--replace-env-vars", *variables)
    else:
        deployed = az.run(
            "containerapp", "create", "--name", app_name, "--resource-group", rg,
            "--environment", environment["id"], "--image", image,
            "--user-assigned", identity["id"], "--registry-server", acr["loginServer"],
            "--registry-identity", identity["id"], "--ingress", "external", "--target-port", "8000",
            "--transport", "http", "--min-replicas", "0", "--max-replicas", "2",
            "--cpu", "1.0", "--memory", "2.0Gi", "--env-vars", *variables,
        )
    url = "https://" + deployed["properties"]["configuration"]["ingress"]["fqdn"]
    print("API_URL=" + url)
    print("MISTRAL_DOCUMENT_AI_ENDPOINT=" + endpoint)
    print("AZURE_AI_PROJECT_ENDPOINT=" + project_endpoint)
    print("AZURE_APPLICATION_INSIGHTS_RESOURCE_ID=" + insights["id"])
    print("Waiting for health. RBAC can take several minutes; no alternate credentials will be used.")
    for attempt in range(12):
        try:
            with urlopen(url + "/health", timeout=15) as response:
                body = json.load(response)
                if response.status == 200 and body.get("status") == "healthy":
                    print("Health passed. Run the authenticated synthetic smoke test next.")
                    return url
        except (OSError, ValueError):
            if attempt == 11:
                raise DeploymentError("Health did not become ready; inspect Container Apps revision status")
        time.sleep(10)
    raise DeploymentError("Unexpected health response; deployment not verified")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Create/update resources and incur Azure charges")
    parser.add_argument("--update-existing-app", action="store_true")
    parser.add_argument(
        "--express", action="store_true",
        help="Host the API in Container Apps Express (preview); requires containerapp extension 1.3.0b5",
    )
    args = parser.parse_args()
    try:
        config = load_config(args.env_file)
        if not args.apply:
            print("Configuration valid. No Azure calls made.")
            print("API hosting: " + ("Container Apps Express (preview; containerapp 1.3.0b5 required)." if args.express
                                     else "standard Container Apps (Workload Profiles for new environments)."))
            print("With --apply: reuse named resources; create missing groups/Foundry account/project/models/monitoring/ACR/identity/environment/API.")
            print("No resource deletion; existing model deployments are never overwritten.")
            print("Existing API update requires --update-existing-app. Review docs/azure-runbook.md first.")
            return 0
        deploy(config, reuse_app=args.update_existing_app, express=args.express)
        return 0
    except (DeploymentError, KeyError) as exc:
        print(f"Deployment stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
