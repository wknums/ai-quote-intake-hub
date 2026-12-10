"""Explicit opt-in Azure deployment using CLI login and managed identity only."""

import argparse
import json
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

ROOT = Path(__file__).resolve().parents[1]
RESOURCE_API = "2024-10-01"
REQUIRED = (
    "AZURE_SUBSCRIPTION_ID", "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID",
    "AZURE_LOCATION", "AZURE_RESOURCE_GROUP", "AZURE_ACR_NAME",
    "AZURE_CONTAINERAPP_ENVIRONMENT", "AZURE_CONTAINERAPP_NAME",
    "AZURE_IDENTITY_NAME", "AZURE_AI_ACCOUNT_NAME",
    "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME",
)


class DeploymentError(RuntimeError):
    """A deployment step failed; no alternate authentication is attempted."""


def load_config(path: Path) -> dict[str, str]:
    if not path.is_file() or not path.name.startswith(".env_"):
        raise DeploymentError("Supply an existing private .env_<environment> file")
    values = dotenv_values(path, interpolate=False)
    if any(re.search(r"secret|password|api.?key|access.?token|connection.?string", k, re.I) for k in values):
        raise DeploymentError("Credential settings are not supported in environment files")
    config = {k: v.strip() for k, v in values.items() if isinstance(v, str) and v.strip()}
    missing = [k for k in REQUIRED if not config.get(k)]
    if missing:
        raise DeploymentError("Fill required settings: " + ", ".join(missing))
    for key in ("AZURE_SUBSCRIPTION_ID", "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID"):
        try:
            uuid.UUID(config[key])
        except ValueError as exc:
            raise DeploymentError(f"{key} must be a UUID") from exc
    for key in REQUIRED[3:]:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", config[key]):
            raise DeploymentError(f"Invalid name in {key}")
    if not re.fullmatch(r"[a-zA-Z0-9]{5,50}", config["AZURE_ACR_NAME"]):
        raise DeploymentError("AZURE_ACR_NAME must be 5-50 letters/digits")
    for key in ("AZURE_ACR_RESOURCE_GROUP", "AZURE_ENVIRONMENT_RESOURCE_GROUP", "AZURE_AI_RESOURCE_GROUP"):
        config[key] = config.get(key, config["AZURE_RESOURCE_GROUP"])
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", config[key]):
            raise DeploymentError(f"Invalid resource group in {key}")
    return config


class Azure:
    def __init__(self, config: dict[str, str]):
        executable = shutil.which("az")
        if not executable:
            raise DeploymentError("Azure CLI is missing. Install it and run az login first")
        self.executable = executable
        self.subscription = config["AZURE_SUBSCRIPTION_ID"]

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
        result = subprocess.run(
            [self.executable, *args, "--subscription", self.subscription,
             "--only-show-errors", "--output", "json"],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        if result.returncode:
            # Azure may put identifiers in errors. Keep diagnostics local, out of source.
            print(result.stderr, file=sys.stderr)
            raise DeploymentError("Azure command failed: " + " ".join(args[:3]))
        try:
            return json.loads(result.stdout) if result.stdout.strip() else None
        except json.JSONDecodeError as exc:
            raise DeploymentError("Azure CLI returned unexpected output") from exc


def named(items: list[dict], name: str) -> dict | None:
    return next((item for item in items if item["name"].casefold() == name.casefold()), None)


def ensure_role(az: Azure, principal: str, scope: str, role: str) -> None:
    assignments = az.run("role", "assignment", "list", "--scope", scope, "--all")
    if any(a.get("principalId", "").lower() == principal.lower() and a.get("roleDefinitionName") == role
           for a in assignments):
        return
    assignment_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{scope.lower()}/{principal.lower()}/{role}"))
    az.run(
        "role", "assignment", "create", "--name", assignment_id,
        "--assignee-object-id", principal, "--assignee-principal-type", "ServicePrincipal",
        "--role", role, "--scope", scope,
    )


def choose_model(catalog: list[dict], config: dict[str, str], prefix: str) -> dict:
    name = config.get(f"{prefix}_MODEL_NAME", "mistral-document-ai-2505" if prefix == "OCR" else "gpt-4.1")
    version = config.get(f"{prefix}_MODEL_VERSION")
    sku = config.get(f"{prefix}_MODEL_SKU", "GlobalStandard")
    candidates = [
        model for model in catalog
        if model.get("name", "").casefold() == name.casefold()
        and (not version or model.get("version") == version)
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


def deploy(config: dict[str, str], *, reuse_app: bool = False) -> str:
    az = Azure(config)
    account_context = az.run("account", "show")
    if account_context["tenantId"].lower() != config["AZURE_TENANT_ID"].lower():
        raise DeploymentError("Subscription tenant differs from AZURE_TENANT_ID")
    # Read before creating anything; a permission failure is never treated as absence.
    groups = az.run("group", "list")
    for group in dict.fromkeys(config[k] for k in (
        "AZURE_RESOURCE_GROUP", "AZURE_ACR_RESOURCE_GROUP",
        "AZURE_ENVIRONMENT_RESOURCE_GROUP", "AZURE_AI_RESOURCE_GROUP",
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
            "--custom-domain", ai_name, "--yes",
        )
        az.run("resource", "update", "--ids", ai["id"],
               "--set", "properties.disableLocalAuth=true")
    if ai.get("kind") not in {"AIServices", "OpenAI"}:
        raise DeploymentError("AI account must support Azure AI model deployments and Entra inference")
    endpoint = ai["properties"]["endpoint"].rstrip("/")
    configured_endpoint = config.get("MISTRAL_DOCUMENT_AI_ENDPOINT", "").rstrip("/")
    if configured_endpoint and configured_endpoint != endpoint:
        raise DeploymentError("Configured AI endpoint differs from the selected account")
    ensure_deployments(az, ai, config)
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
    for scope, role in (
        (acr["id"], "AcrPull"),
        (ai["id"], "Cognitive Services User"),
        (ai["id"], "Cognitive Services OpenAI User"),
    ):
        ensure_role(az, identity["principalId"], scope, role)
    env_rg, env_name = config["AZURE_ENVIRONMENT_RESOURCE_GROUP"], config["AZURE_CONTAINERAPP_ENVIRONMENT"]
    environment = named(az.run("containerapp", "env", "list", "--resource-group", env_rg), env_name)
    if environment is None:
        environment = az.run(
            "containerapp", "env", "create", "--resource-group", env_rg, "--name", env_name,
            "--location", config["AZURE_LOCATION"], "--logs-destination", "none",
        )
    tag = "build-" + uuid.uuid4().hex[:12]
    image = f"{acr['loginServer']}/quote-intake-api:{tag}"
    az.run("acr", "build", "--registry", acr_name, "--resource-group", acr_rg,
           "--image", f"quote-intake-api:{tag}", "--no-logs",
           "--file", str(Path("api") / "Dockerfile"), str(ROOT))
    variables = [
        "AZURE_HOSTED=true", f"AZURE_TENANT_ID={config['AZURE_TENANT_ID']}",
        f"API_ENTRA_CLIENT_ID={config['API_ENTRA_CLIENT_ID']}",
        f"AZURE_CLIENT_ID={identity['clientId']}", f"MISTRAL_DOCUMENT_AI_ENDPOINT={endpoint}",
        f"MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME={config['MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME']}",
        f"MODEL_DEPLOYMENT_NAME={config['MODEL_DEPLOYMENT_NAME']}",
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
    args = parser.parse_args()
    try:
        config = load_config(args.env_file)
        if not args.apply:
            print("Configuration valid. No Azure calls made.")
            print("With --apply: reuse named resources; create missing groups/account/models/ACR/identity/environment/API.")
            print("No resource deletion; existing model deployments are never overwritten.")
            print("Existing API update requires --update-existing-app. Review docs/azure-runbook.md first.")
            return 0
        deploy(config, reuse_app=args.update_existing_app)
        return 0
    except (DeploymentError, KeyError) as exc:
        print(f"Deployment stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
