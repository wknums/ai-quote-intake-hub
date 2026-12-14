"""Opt-in, secretless Microsoft Entra setup for Azure runbook step 2."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlencode
import uuid

from dotenv import set_key

from api.auth import INVOKE_ROLE
from scripts.deploy import Azure, DeploymentError, load_environment_values

GRAPH = "https://graph.microsoft.com/v1.0"
CLI_CLIENT_ID = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"
APP_FIELDS = "id,appId,displayName,signInAudience,identifierUris,api,appRoles,optionalClaims"


class SetupError(ValueError):
    """Setup cannot proceed safely with the supplied directory configuration."""


def guid(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise SetupError(f"{label} must be a UUID")
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise SetupError(f"{label} must be a UUID") from exc


def graph(az: Azure, method: str, path: str, body: dict | None = None):
    args = ["rest", "--method", method, "--url", GRAPH + path]
    if body is not None:
        args.extend(("--body", json.dumps(body)))
    return az.run(*args)


def graph_list(az: Azure, path: str, **query: str) -> list[dict]:
    base = GRAPH + path
    page = base + "?" + urlencode(query)
    items, seen = [], set()
    while page:
        if not page.startswith(base + "?") or page in seen:
            raise SetupError("Unexpected Microsoft Graph continuation URL")
        seen.add(page)
        result = az.run("rest", "--method", "get", "--url", page)
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise SetupError("Microsoft Graph returned an invalid collection")
        if any(not isinstance(item, dict) for item in result["value"]):
            raise SetupError("Microsoft Graph returned an invalid directory object")
        items.extend(result["value"])
        page = result.get("@odata.nextLink")
    return items


def one_or_none(items: list[dict], label: str) -> dict | None:
    if len(items) > 1:
        raise SetupError(f"Multiple {label} found; specify an unambiguous API_ENTRA_CLIENT_ID")
    return items[0] if items else None


def check_tenant(az: Azure, tenant: str) -> None:
    account = az.run("account", "show")
    if not isinstance(account, dict) or guid(account.get("tenantId"), "Signed-in tenant") != tenant:
        raise SetupError("Azure CLI tenant differs from the required directory tenant; sign in to that tenant first")


def find_application(az: Azure, client_id: str | None, display_name: str) -> dict | None:
    field, value = ("appId", client_id) if client_id else ("displayName", display_name)
    escaped = value.replace("'", "''")
    matches = graph_list(az, "/applications", **{
        "$filter": f"{field} eq '{escaped}'",
        "$select": APP_FIELDS,
    })
    app = one_or_none(matches, "app registrations")
    if client_id and app is None:
        raise SetupError("Configured API_ENTRA_CLIENT_ID was not found; no replacement was created")
    return app


def application_patch(app: dict, *, preauthorize_cli: bool = True) -> tuple[dict, str]:
    if app.get("signInAudience") != "AzureADMyOrg":
        raise SetupError("Existing API registration must be single-tenant; review it manually")
    client_id = guid(app.get("appId"), "Application client ID")
    api = deepcopy(app.get("api") or {})
    scopes = api.get("oauth2PermissionScopes") or []
    scope = one_or_none([item for item in scopes if item.get("value") == "access_as_user"], "access_as_user scopes")
    if scope:
        if scope.get("type") != "Admin" or scope.get("isEnabled") is not True:
            raise SetupError("Existing access_as_user scope must be enabled and admin-consent-only; review it manually")
        scope_id = guid(scope.get("id"), "Delegated scope ID")
    else:
        scope_id = str(uuid.uuid5(uuid.UUID(client_id), "access_as_user"))
        scopes.append({
            "id": scope_id, "value": "access_as_user", "type": "Admin", "isEnabled": True,
            "adminConsentDisplayName": "Call quote intake document operations",
            "adminConsentDescription": "Call quote intake document operations as the signed-in user.",
        })
    api["oauth2PermissionScopes"] = scopes
    api["requestedAccessTokenVersion"] = 2
    if preauthorize_cli:
        clients = api.get("preAuthorizedApplications") or []
        cli = one_or_none([item for item in clients if item.get("appId", "").lower() == CLI_CLIENT_ID], "Azure CLI preauthorizations")
        if cli is None:
            clients.append({"appId": CLI_CLIENT_ID, "delegatedPermissionIds": [scope_id]})
        elif scope_id not in cli["delegatedPermissionIds"]:
            cli["delegatedPermissionIds"].append(scope_id)
        api["preAuthorizedApplications"] = clients

    roles = [{key: value for key, value in item.items() if key != "origin"} for item in app.get("appRoles") or []]
    original_roles = deepcopy(roles)
    role = one_or_none([item for item in roles if item.get("value") == INVOKE_ROLE], "Quote Intake Invoke roles")
    if role:
        if role.get("isEnabled") is not True or not {"User", "Application"}.issubset(role.get("allowedMemberTypes") or []):
            raise SetupError("Existing Invoke role must be enabled for Users/Groups and Applications; review it manually")
        role_id = guid(role.get("id"), "Invoke role ID")
    else:
        role_id = str(uuid.uuid5(uuid.UUID(client_id), INVOKE_ROLE))
        roles.append({
            "id": role_id, "value": INVOKE_ROLE, "displayName": "Quote Intake Invoke",
            "description": "Invoke quote intake document operations.",
            "allowedMemberTypes": ["User", "Application"], "isEnabled": True,
        })

    claims = deepcopy(app.get("optionalClaims") or {})
    access_claims = claims.get("accessToken") or []
    if not any(item.get("name") == "idtyp" for item in access_claims):
        access_claims.append({"name": "idtyp", "source": None, "essential": False, "additionalProperties": []})
    claims["accessToken"] = access_claims
    uris = list(app.get("identifierUris") or [])
    if f"api://{client_id}" not in uris:
        uris.append(f"api://{client_id}")
    changes = {key: value for key, value in {
        "api": api, "optionalClaims": claims, "identifierUris": uris,
    }.items() if app.get(key) != value}
    if roles != original_roles:
        changes["appRoles"] = roles
    return changes, role_id


def find_service_principal(az: Azure, client_id: str) -> dict | None:
    return one_or_none(graph_list(az, "/servicePrincipals", **{
        "$filter": f"appId eq '{client_id}'", "$select": "id,appId,appRoles",
    }), "API enterprise applications")


def wait_for_invoke_role(az: Azure, principal_id: str, role_id: str) -> None:
    for attempt in range(16):
        principal = graph(az, "get", f"/servicePrincipals/{principal_id}?$select=appRoles")
        if not isinstance(principal, dict):
            raise SetupError("Microsoft Graph returned an invalid enterprise application")
        if any(role.get("id") == role_id and role.get("isEnabled") is True
               for role in principal.get("appRoles") or []):
            return
        if attempt < 15:
            time.sleep(2)
    raise SetupError("Invoke role has not propagated to the enterprise application; wait and rerun")


def assign_api_role(az: Azure, principal_id: str, role_id: str, assignees: list[str]) -> None:
    if not assignees:
        return
    wait_for_invoke_role(az, principal_id, role_id)
    existing = graph_list(az, f"/servicePrincipals/{principal_id}/appRoleAssignedTo", **{
        "$select": "principalId,resourceId,appRoleId",
    })
    assigned = {item["principalId"].lower() for item in existing
                if item.get("appRoleId") == role_id and item.get("resourceId", "").lower() == principal_id}
    for assignee in dict.fromkeys(assignees):
        if assignee not in assigned:
            graph(az, "post", f"/servicePrincipals/{principal_id}/appRoleAssignedTo", {
                "principalId": assignee, "resourceId": principal_id, "appRoleId": role_id,
            })


def save_environment(path: Path, values: dict[str, str]) -> None:
    if not path.name.startswith(".env_") or path.name == ".env_example" or not path.is_file():
        raise SetupError("Update only an existing private .env_<environment> file")
    for key, value in values.items():
        success, _, _ = set_key(str(path), key, value, quote_mode="never")
        if success is not True:
            raise SetupError(f"Could not save {key} into the chosen environment file")


def setup(az: Azure, tenant: str, client_id: str | None, display_name: str,
          users: list[str], groups: list[str]) -> str:
    check_tenant(az, tenant)
    for collection, objects in (("users", users), ("groups", groups)):
        for object_id in dict.fromkeys(objects):
            target = graph(az, "get", f"/{collection}/{object_id}?$select=id,securityEnabled" if collection == "groups"
                           else f"/users/{object_id}?$select=id")
            if not isinstance(target, dict) or guid(target.get("id"), "Assignee object ID") != object_id:
                raise SetupError("Could not verify the requested role assignee")
            if collection == "groups" and target.get("securityEnabled") is not True:
                raise SetupError("Only security-enabled groups can receive the API role")
    app = find_application(az, client_id, display_name)
    if app is None:
        app = graph(az, "post", "/applications", {"displayName": display_name, "signInAudience": "AzureADMyOrg"})
    if not isinstance(app, dict):
        raise SetupError("Microsoft Graph did not return the application")
    object_id = guid(app.get("id"), "Application object ID")
    client_id = guid(app.get("appId"), "Application client ID")
    print("API_ENTRA_CLIENT_ID=" + client_id)
    # Graph validates preauthorization against scopes published by an earlier update.
    for preauthorize_cli in (False, True):
        changes, role_id = application_patch(app, preauthorize_cli=preauthorize_cli)
        if changes:
            graph(az, "patch", f"/applications/{object_id}", changes)
            app = graph(az, "get", f"/applications/{object_id}?$select={APP_FIELDS}")
            if not isinstance(app, dict) or application_patch(app, preauthorize_cli=preauthorize_cli)[0]:
                raise SetupError("Application settings were not verified; wait and rerun")
    principal = find_service_principal(az, client_id)
    if principal is None:
        principal = graph(az, "post", "/servicePrincipals", {"appId": client_id})
    if not isinstance(principal, dict):
        raise SetupError("Microsoft Graph did not return the enterprise application")
    principal_id = guid(principal.get("id"), "Enterprise application object ID")
    assign_api_role(az, principal_id, role_id, users + groups)
    return client_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--display-name", help="Defaults to AI Quote Intake API - <environment>")
    parser.add_argument("--user-object-id", action="append", default=[], help="Explicit user object ID; repeat for each user")
    parser.add_argument("--group-object-id", action="append", default=[], help="Explicit security group object ID; repeat as needed")
    parser.add_argument("--apply", action="store_true", help="Change Entra configuration and save resulting IDs into the env file")
    args = parser.parse_args()
    try:
        if args.env_file.name == ".env_example":
            raise SetupError("Use a private .env_<environment> file, not the template")
        config = load_environment_values(args.env_file)
        tenant = guid(config.get("API_ENTRA_TENANT_ID") or config.get("AZURE_TENANT_ID"),
                      "API_ENTRA_TENANT_ID (or AZURE_TENANT_ID)")
        client_id = guid(config["API_ENTRA_CLIENT_ID"], "API_ENTRA_CLIENT_ID") if config.get("API_ENTRA_CLIENT_ID") else None
        name = args.display_name if args.display_name is not None else "AI Quote Intake API - " + args.env_file.name[5:]
        if not name.strip() or len(name) > 256:
            raise SetupError("Display name must contain 1..256 characters")
        users = [guid(value, "User object ID") for value in args.user_object_id]
        groups = [guid(value, "Group object ID") for value in args.group_object_id]
        if not args.apply:
            print("Configuration valid. No Azure/Graph calls or file changes made.")
            print("With --apply: create/reuse the API registration and enterprise application; configure v2 tokens,")
            print("scope, Invoke role, idtyp and Azure CLI preauthorization; assign only the supplied users/groups.")
            print("Save API_ENTRA_TENANT_ID and API_ENTRA_CLIENT_ID; preserve the Azure hosting tenant. No credentials or broad consent.")
            return 0
        client_id = setup(Azure({}), tenant, client_id, name, users, groups)
        save_environment(args.env_file, {"API_ENTRA_TENANT_ID": tenant, "API_ENTRA_CLIENT_ID": client_id})
        print("Saved resulting IDs into the chosen environment file; reload it in each shell.")
        if not users and not groups:
            print("No users/groups were assigned. Run scripts.assign_permissions for the installer, or rerun with explicit assignees.")
        print("Power Automate connector consent and any tenant-required admin approval remain separate.")
        return 0
    except (SetupError, DeploymentError, OSError) as exc:
        print(f"Entra setup stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
