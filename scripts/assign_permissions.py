"""Opt-in runtime managed-identity and signed-in installer permissions."""

import argparse
from pathlib import Path
import sys

from api.auth import INVOKE_ROLE
from scripts.deploy import (
    Azure, DeploymentError, PROJECT_RESOURCE_API, ensure_role,
    inference_role_scopes, load_config, runtime_role_scopes,
)
from scripts.entra_setup import (
    SetupError, application_patch, assign_api_role, check_tenant,
    find_application, find_service_principal, guid, save_environment,
)


def read_resource(az: Azure, resource_id: str, *, api_version: str | None = None) -> dict:
    args = ["resource", "show", "--ids", resource_id]
    if api_version:
        args.extend(("--api-version", api_version))
    result = az.run(*args)
    if not isinstance(result, dict) or result.get("id", "").lower() != resource_id.lower():
        raise SetupError("Azure did not return the requested resource; no replacement was created")
    return result


def grant(az: Azure, config: dict[str, str], *, runtime_only: bool = False) -> str:
    tenant = guid(config["AZURE_TENANT_ID"], "AZURE_TENANT_ID")
    api_tenant = guid(config.get("API_ENTRA_TENANT_ID") or tenant, "API_ENTRA_TENANT_ID")
    if api_tenant != tenant and not runtime_only:
        raise SetupError("Separate tenants require --runtime-only here; assign API roles with scripts.entra_setup in the API tenant")
    check_tenant(az, guid(config["AZURE_TENANT_ID"], "AZURE_TENANT_ID"))
    if not runtime_only:
        user_id = guid(az.run("ad", "signed-in-user", "show", "--query", "id"), "Signed-in installer user ID")
        app = find_application(az, config["API_ENTRA_CLIENT_ID"], "")
        if app is None:
            raise SetupError("API registration is missing; complete Azure runbook step 2 first")
        changes, role_id = application_patch(app)
        if changes:
            raise SetupError("API registration is incomplete; run scripts.entra_setup or finish step 2 first")
        principal = find_service_principal(az, config["API_ENTRA_CLIENT_ID"])
        if principal is None:
            raise SetupError("API enterprise application is missing; run scripts.entra_setup first")
        api_principal_id = guid(principal.get("id"), "API enterprise application ID")

    base = f"/subscriptions/{config['AZURE_SUBSCRIPTION_ID']}/resourceGroups/"
    identity_id = (
        base + config["AZURE_RESOURCE_GROUP"] + "/providers/Microsoft.ManagedIdentity/userAssignedIdentities/"
        + config["AZURE_IDENTITY_NAME"]
    )
    account_id = base + config["AZURE_AI_RESOURCE_GROUP"] + "/providers/Microsoft.CognitiveServices/accounts/" + config["AZURE_AI_ACCOUNT_NAME"]
    project_id = account_id + "/projects/" + config["AZURE_AI_PROJECT_NAME"]
    acr_id = base + config["AZURE_ACR_RESOURCE_GROUP"] + "/providers/Microsoft.ContainerRegistry/registries/" + config["AZURE_ACR_NAME"]
    insights_id = base + config["AZURE_MONITOR_RESOURCE_GROUP"] + "/providers/Microsoft.Insights/components/" + config["AZURE_APPLICATION_INSIGHTS_NAME"]
    identity = read_resource(az, identity_id)
    account = read_resource(az, account_id, api_version=PROJECT_RESOURCE_API)
    project = read_resource(az, project_id, api_version=PROJECT_RESOURCE_API)
    registry = read_resource(az, acr_id)
    insights = read_resource(az, insights_id)
    identity_properties = identity.get("properties") or {}
    managed_principal_id = guid(identity_properties.get("principalId"), "Managed identity principal ID")
    client_id = guid(identity_properties.get("clientId"), "Managed identity client ID")
    if config.get("AZURE_CLIENT_ID") and guid(config["AZURE_CLIENT_ID"], "AZURE_CLIENT_ID") != client_id:
        raise SetupError("AZURE_CLIENT_ID does not match the named managed identity; review the env file")
    if account.get("kind") != "AIServices" or (account.get("properties") or {}).get("allowProjectManagement") is not True:
        raise SetupError("Configured account must be a project-enabled Foundry AIServices account")
    if (project.get("properties") or {}).get("provisioningState") != "Succeeded":
        raise SetupError("Foundry project must finish provisioning before permissions are assigned")
    if (registry.get("properties") or {}).get("roleAssignmentMode", "").lower() == "abacrepositorypermissions":
        raise SetupError("ABAC-enabled ACR requires a deliberately scoped repository-role setup")
    if (insights.get("properties") or {}).get("DisableLocalAuth") is not True:
        raise SetupError("Application Insights must disable local authentication before reuse")

    # Resolve and validate every target before granting anything.
    if not runtime_only:
        assign_api_role(az, api_principal_id, role_id, [user_id])
    for scope, role in runtime_role_scopes(acr_id, account_id, project_id, insights_id):
        ensure_role(az, managed_principal_id, scope, role)
    if not runtime_only:
        for scope, role in inference_role_scopes(account_id, project_id):
            ensure_role(az, user_id, scope, role, principal_type="User")
        print(f"Assigned {INVOKE_ROLE} and local inference roles to the signed-in installer.")
    print("Assigned image-pull, inference, project and telemetry ingestion roles to the API managed identity.")
    return client_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Grant narrowly scoped roles and save AZURE_CLIENT_ID into the env file")
    parser.add_argument("--runtime-only", action="store_true", help="Grant only managed-identity Azure roles; no user or API directory grants")
    args = parser.parse_args()
    try:
        if args.env_file.name == ".env_example":
            raise SetupError("Use a private .env_<environment> file, not the template")
        config = load_config(args.env_file)
        if not args.apply:
            print("Configuration valid. No Azure/Graph calls or file changes made.")
            if args.runtime_only:
                print("With --apply: resolve existing resources and grant only API managed-identity runtime roles.")
            else:
                print("With --apply: resolve existing resources and the signed-in human installer;")
                print("grant runtime identity roles, local Foundry inference roles and the installer's API Invoke role.")
                if config["API_ENTRA_TENANT_ID"].lower() != config["AZURE_TENANT_ID"].lower():
                    raise SetupError("Separate tenants require --runtime-only; API directory grants are a separate step")
            print("Save the resolved managed identity client ID into AZURE_CLIENT_ID. No resources are created.")
            return 0
        client_id = grant(Azure(config), config, runtime_only=args.runtime_only)
        save_environment(args.env_file, {"AZURE_CLIENT_ID": client_id})
        print("Saved AZURE_CLIENT_ID into the chosen env file; reload it. Keep AZURE_HOSTED=false for local execution.")
        print("RBAC propagation and fresh sign-in/token acquisition may be needed before synthetic tests.")
        return 0
    except (SetupError, DeploymentError, OSError) as exc:
        print(f"Permission setup stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
