# Azure deployment: create missing resources, reuse existing ones

These are administrator/maker instructions, not a claim that Azure has already
been deployed. Commands below use PowerShell on Windows; Python scripts also
work on Linux/macOS.

## 1. Prepare access and tools

1. Install Python 3.11+ and a current Azure CLI. Sign in to the correct tenant:

   ```powershell
   az login --tenant <your-tenant-id>
   az account set --subscription <your-subscription-id>
   az extension add --name containerapp --upgrade
   ```

2. Ask the administrator to register `Microsoft.App`, `Microsoft.OperationalInsights`,
   `Microsoft.ContainerRegistry`, `Microsoft.ManagedIdentity` and
   `Microsoft.CognitiveServices` if not already registered.
3. The deployment operator needs permission to create/update the chosen resources,
   build images with ACR Tasks, and assign narrowly scoped RBAC roles.
   Typically this is Contributor plus Role Based Access Control Administrator
   at the chosen scopes. Do not assign those roles to the API's runtime identity.
4. Confirm regional model availability, subscription quota, marketplace model
   terms, networking and cost limits. Accept required model terms explicitly
   in Foundry before running deployment. The script does not accept terms,
   bypass quota, switch to keys, or delete failed deployments.
5. From the repository root install the dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python -m pip install -r requirements-dev.txt
   ```

## 2. Register the API in Microsoft Entra

An application administrator performs these steps once per environment.
Do not create a client secret or certificate.

1. Entra admin center -> **App registrations -> New registration**.
   Name: **AI Quote Intake API**, supported accounts: this organization only.
   No redirect URI is required for this resource API.
2. Record **Directory (tenant) ID** and **Application (client) ID** privately.
   Create/find its **Enterprise application** in the same tenant.
3. In the app manifest, set `api.requestedAccessTokenVersion` to **2**.
   In older manifest views this may be named `accessTokenAcceptedVersion`.
   Do not change implicit-flow or public-client settings to achieve this.
4. **Expose an API** -> Application ID URI: `api://<application-client-id>`.
   Add delegated scope **access_as_user**, admin consent only, enabled.
   Give it a clear description: "Call quote intake document operations".
5. **App roles -> Create app role**:
   display name **Quote Intake Invoke**, value **QuoteIntake.Invoke**,
   allowed member types **Users/Groups and Applications**, enabled.
6. **Token configuration -> Add optional claim -> Access -> idtyp**.
   This is required if an application/managed identity will call this API.
   App-only tokens need both `idtyp=app` and the assigned app role.
7. For local testing, **Expose an API -> Authorized client applications**:
   add the Microsoft Azure CLI first-party client application
   `04b07795-8ddb-461a-bbee-02f9e1bf7b46`, authorize **access_as_user**.
   Have the administrator grant any tenant-required consent. This authorizes
   that client, not every user: runtime still requires the app role.
8. **Enterprise applications -> API application -> Users and groups**:
   assign the intended developer/test user and flow connection user the
   **Quote Intake Invoke** role. Check the actual role claim in a synthetic
   request; do not print or commit access tokens.
9. For Power Automate's separate client, follow the consent instructions in
   [the Power Platform runbook](power-platform-runbook.md#3-configure-delegated-authentication-and-connections).
   Do not guess its connector client ID or grant broad permissions.

Subscription IAM roles and this API application role are **different**.
Azure Contributor alone cannot invoke this API or run model inference.

## 3. Create one private configuration file per environment

```powershell
Copy-Item .env_example .env_dev
```

1. Fill subscription, tenant and API application IDs.
2. Set the resource group, location, ACR, container environment, container app,
   managed identity and AI account names. Use globally unique ACR/AI names.
3. For an existing resource, enter its exact name and resource group:
   `AZURE_ACR_RESOURCE_GROUP`, `AZURE_ENVIRONMENT_RESOURCE_GROUP`,
   `AZURE_AI_RESOURCE_GROUP`. Blank means the main `AZURE_RESOURCE_GROUP`.
   Resources must belong to the configured subscription and tenant.
4. Enter existing **deployment names**, not catalog model names, for
   `MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME` and `MODEL_DEPLOYMENT_NAME`.
   Both must be in the chosen AI account. For new deployments select matching
   OCR/TEXT model name, optional version, SKU and capacity.
5. New model defaults are suggestions, not promises of current availability.
   The deployer checks the account's live catalog and uses its actual model
   format/version. It stops on ambiguity/unsupported model/SKU/capacity.
   Existing named model deployments are never overwritten.
6. Initially leave `MISTRAL_DOCUMENT_AI_ENDPOINT` blank for deployment; fill
   it from the deployment output before local runtime testing. An explicitly
   supplied endpoint must match the chosen AI account.
7. Keep `AZURE_HOSTED=false` for local tests. Deployment sets it to true inside
   the Azure container and supplies the managed identity client ID.
8. These files contain private configuration, **not credentials**. They are
   Git-ignored and excluded from image contexts. Never add keys, secrets,
   passwords, bearer tokens or connection strings. Existing shell variables
   take priority over an explicit runtime `ENV_FILE`; clear stale settings
   or start a fresh terminal when switching environments.

## 4. Review, then deploy explicitly

Validate without any Azure call or resource change:

```powershell
.\.venv\Scripts\python -m scripts.deploy --env-file .env_dev
```

After reviewing names, roles, costs and model terms, run:

```powershell
.\.venv\Scripts\python -m scripts.deploy --env-file .env_dev --apply
```

If updating an existing API is intentional, additionally pass
`--update-existing-app`. **This replaces its runtime environment variables**;
review the existing app first. An existing app in a different environment is
not moved.

The script:

1. Confirms the configured subscription tenant; lists resources before deciding
   what is missing. A permission/network failure is not treated as "not found".
2. Reuses named resources or creates missing groups, AI account/model
   deployments, RBAC-only ACR, user-assigned identity, Container Apps
   environment and API.
3. Disables local authentication on a **new** AI account. It does not silently
   alter authentication on an existing shared AI account.
4. Assigns **AcrPull** on ACR and **Cognitive Services User** plus
   **Cognitive Services OpenAI User** on the AI account to the API identity.
5. Builds the production API image with ACR Tasks and pulls with managed
   identity. No Docker/Podman daemon is required for this cloud build.
6. Configures HTTPS external ingress to the API, scale 0..2, and the identity.
   Business endpoints remain bearer/role protected. The environment is created
   without a Log Analytics destination; add approved observability/retention
   separately, without logging document bodies or tokens.
7. Prints the API URL/account endpoint and verifies health. **Health is not an
   extraction/authentication acceptance test**.

The script refuses admin-enabled ACR and ABAC-enabled ACR rather than silently
weakening or changing a shared registry. For this simple deployer choose an
RBAC registry with ARM-token authentication enabled, or ask the administrator
to adapt scoped ABAC Tasks/repository roles deliberately. Enable a registry's
ARM-token authentication only after reviewing its policy:

```powershell
az acr config authentication-as-arm show --registry <registry-name>
az acr config authentication-as-arm update --registry <registry-name> --status enabled
```

RBAC propagation may require several minutes. On failure inspect the reported
step, correct the cause and rerun. Existing resources are retained. The script
does not perform destructive rollback.

## 5. Verify real inference and the flow connection

1. Put the displayed AI endpoint into the private environment file.
   Set `API_URL` to the deployed HTTPS origin for testing the hosted API.
2. Use [the local testing guide](local-testing.md). For local API execution,
   separately give the signed-in developer **Cognitive Services User** and
   **Cognitive Services OpenAI User** on the AI account. Local Streamlit calling
   the hosted API needs only the API scope/role, not model RBAC.
3. Upload only a small synthetic document. Test OCR text, native structured
   OCR and multi-document extraction; inspect all returned fields.
4. Verify no token -> 401, malformed/wrong tenant/audience -> 401, valid token
   without role/scope -> 403, properly assigned user -> success.
5. Finish the Power Automate connection/import tests before enabling any flow.
   Reused deployments must actually support Mistral structured OCR and OpenAI
   JSON chat completions. A matching deployment name is not proof of capability.

## 6. Stop or roll back safely

Stop local containers using the local guide. For Azure, inspect revisions and
route traffic back to a previously known-good revision if necessary. Do not
delete a shared resource group or reused AI account/registry. Remove only
newly created, reviewed resources and their dedicated role assignments through
your normal change process.

References:
[managed identity image pull](https://learn.microsoft.com/azure/container-apps/managed-identity-image-pull),
[AI account model catalog](https://learn.microsoft.com/rest/api/aiservices/accountmanagement/accounts/list-models),
[Entra application roles](https://learn.microsoft.com/entra/identity-platform/howto-add-app-roles-in-apps).
