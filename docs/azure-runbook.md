# Azure deployment: create missing resources, reuse existing ones

These are administrator/maker instructions, not a claim that Azure has already
been deployed. Commands below include **PowerShell** and **Git Bash on Windows**.
Choose one shell and run from the repository root. Git Bash examples use the
Windows virtual environment's `.venv/Scripts/python`, not `.venv/bin/python`.

## 1. Prepare access and tools

1. Install Python 3.11+ and a current Azure CLI. Prepare and load the chosen
   environment file in section 3 **before signing in or running
   environment-dependent Azure commands**.
   Install the Container Apps extension prerequisite below before deployment.
2. Ask an administrator with subscription-level resource-provider registration
   permission to run section 4 if the required providers are not registered.
3. The deployment operator needs permission to create/update the chosen resources,
   including Foundry projects and monitoring, build images with ACR Tasks, and
   assign narrowly scoped RBAC roles.
   Typically this is Contributor plus Role Based Access Control Administrator
   at the chosen scopes. Do not assign those roles to the API's runtime identity.
4. Confirm regional model availability, subscription quota, marketplace model
   terms, networking and cost limits. Accept required model terms explicitly
   in Foundry before running deployment. The script does not accept terms,
   bypass quota, switch to keys, or delete failed deployments.
5. From the repository root install the dependencies:

   **PowerShell**

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python -m pip install -r requirements-dev.txt
   ```

   **Git Bash**

   ```bash
   python -m venv .venv
   ./.venv/Scripts/python -m pip install -r requirements-dev.txt
   ```

### Container Apps CLI extension prerequisite

Install the **`containerapp` Azure CLI extension version `1.3.0b5`** before using
the deployment script, especially its Express preview option. The explicit
version and `--allow-preview true` avoid selecting an older stable extension
that lacks the required Express behavior. This is a CLI extension, not a Python
virtual-environment package.

**PowerShell**

```powershell
az extension add --name containerapp --version 1.3.0b5 --allow-preview true --upgrade
if ($LASTEXITCODE -ne 0) { throw "Container Apps preview extension installation failed." }
az extension show --name containerapp --query version --output tsv
```

**Git Bash**

```bash
az extension add --name containerapp --version 1.3.0b5 --allow-preview true --upgrade &&
az extension show --name containerapp --query version --output tsv
```

Verify the reported version is `1.3.0b5`. Do not replace it later with an
unpinned stable-only upgrade before trying Express. The scripts do not install
or change CLI extensions automatically.

## 2. Register the API in Microsoft Entra

An application administrator performs these steps once per environment.
Do not create a client secret or certificate.

Choose the **API token directory** before registering anything:

- **Same tenant:** leave `API_ENTRA_TENANT_ID` blank or set it equal to
  `AZURE_TENANT_ID`.
- **Separate D365 and hosting tenants:** set `API_ENTRA_TENANT_ID` to the D365
  connection users' home tenant and register the resource API there.
  Keep `AZURE_TENANT_ID` and the subscription set to the Container Apps/Foundry
  hosting tenant. `API_ENTRA_CLIENT_ID` identifies the D365-tenant registration.
  See the [D365 topology steps](power-platform-runbook.md#choose-the-tenant-topology-first).

The API trusts exactly one issuer, never `common` or a wildcard tenant. Its
hosting-tenant managed identity independently accesses Foundry and monitoring.
No D365 user needs direct Foundry RBAC. Switching an existing deployment's token
directory requires an intentional redeployment and reviewing existing callers;
changing a local environment file alone does not reconfigure a running API.

Choose either [scripted setup (Option A)](#option-a-automate-the-app-registration)
or [manual portal setup (Option B)](#option-b-manual-app-registration).
These are alternatives; you do not need to perform both.

### Option A: automate the app registration

Use `scripts.entra_setup` instead of the manual steps below. First use section
3's file-copy/selection and shell-loading blocks to choose a private `.env_dev`,
`.env_test` or `.env_prod`. Fill **`AZURE_TENANT_ID`** and, for separate
directories, **`API_ENTRA_TENANT_ID`** before loading it;
`API_ENTRA_CLIENT_ID` can remain blank for a new registration. No subscription,
Foundry resources or model settings are required for this step.

The signed-in operator needs **Application Administrator**, **Cloud Application
Administrator**, or equivalent permissions. Azure subscription Contributor is
not sufficient. Azure CLI must also be authorized for the relevant Microsoft
Graph application APIs; assigning users/groups additionally requires directory
read access and app-role-assignment permissions. The script does not grant itself
Graph permissions or bypass tenant consent policies.

**PowerShell**

```powershell
.\.venv\Scripts\python -m scripts.entra_setup --env-file "$env:ENV_FILE"
$apiTenant = if ($env:API_ENTRA_TENANT_ID) { $env:API_ENTRA_TENANT_ID } else { $env:AZURE_TENANT_ID }
az login --tenant "$apiTenant" --allow-no-subscriptions
if ($LASTEXITCODE -ne 0) { throw "Entra administrator sign-in failed." }
.\.venv\Scripts\python -m scripts.entra_setup --env-file "$env:ENV_FILE" --apply
```

**Git Bash**

```bash
./.venv/Scripts/python -m scripts.entra_setup --env-file "$ENV_FILE"
apiTenant="${API_ENTRA_TENANT_ID:-$AZURE_TENANT_ID}"
az login --tenant "$apiTenant" --allow-no-subscriptions &&
./.venv/Scripts/python -m scripts.entra_setup --env-file "$ENV_FILE" --apply
```

Without `--apply`, the script validates local inputs and prints its plan:
**no Azure/Graph calls and no file writes**. With `--apply`, it:

- Checks the signed-in **API token tenant** and creates/reuses the single-tenant app and its
  enterprise application.
- Configures `api://<client-id>`, v2 access tokens, enabled admin-only
  `access_as_user`, enabled `QuoteIntake.Invoke` for Users/Groups and Applications,
  the access-token `idtyp` claim, and Azure CLI preauthorization for that scope.
  The scope is saved and read back first; preauthorization is applied in a
  separate update so Graph can resolve the published permission ID.
- **Writes `API_ENTRA_TENANT_ID` and the resulting `API_ENTRA_CLIENT_ID` into the
  chosen environment file**, preserving `AZURE_TENANT_ID` and other settings/comments. It never writes
  credentials and refuses the public `.env_example` template.

On Windows, the helpers invoke Azure CLI through its installation's isolated
Python runtime instead of `az.cmd`, so encoded Graph URLs retain their `&` and
`%` characters in both Git Bash and PowerShell. A `%24select is not recognized`
error is local batch-command parsing, not a reason to grant broader Graph
permissions: update the scripts and rerun the same command. If the CLI runtime
cannot be found, repair the Windows Azure CLI installation rather than removing
query filters or adding shell escapes.

If `API_ENTRA_CLIENT_ID` is set, only that app is reused; a lookup failure does
not create a replacement. Otherwise the default display name is
**AI Quote Intake API - &lt;environment&gt;**, for example
**AI Quote Intake API - test**. Override it with `--display-name` if needed.
Only one exact name match can be reused; ambiguous names stop the script.
Existing scope/role IDs and unrelated settings are preserved. Incompatible
single-tenant, scope or role settings stop for administrator review rather than
silently converting a shared app.

No user is assigned implicitly at this stage. The
[permissions script](#optional-assign-runtime-and-local-installer-permissions)
below assigns the signed-in installer after Azure resources exist. To assign
the flow connection user now, rerun with its **directory object ID**, not a
client ID or email address; replace the placeholder:

**PowerShell**

```powershell
$flowUserObjectId = "<flow-connection-user-object-id>"
.\.venv\Scripts\python -m scripts.entra_setup --env-file "$env:ENV_FILE" --user-object-id "$flowUserObjectId" --apply
```

**Git Bash**

```bash
flowUserObjectId="<flow-connection-user-object-id>"
./.venv/Scripts/python -m scripts.entra_setup --env-file "$ENV_FILE" --user-object-id "$flowUserObjectId" --apply
```

Repeat `--user-object-id` or use repeatable `--group-object-id` for explicit
security groups. Group-based application assignment needs the appropriate
Entra licensing. Existing matching assignments are reused, not duplicated.
The helper does not create secrets/certificates or redirect URIs, change
public-client/implicit-flow settings, grant tenant-wide consent, or guess
Power Automate's client ID.

After success, **reload the file in each shell** using section 3: changing a file
does not refresh already exported variables. Continue with the remaining
configuration in section 3; do not repeat the manual setup below. Any
tenant-required approval and Power Automate connector consent in the Power
Platform runbook still apply. On a propagation/permission error, inspect the
reported step and rerun after resolving it; no resource is deleted or rolled
back automatically. A rerun reuses a partially configured registration and its
existing scope/role IDs; do not delete the registration to restart setup.

### Option B: manual app registration

1. Switch Entra admin center to the **API token directory** selected above,
   then **App registrations -> New registration**.
   Name: **AI Quote Intake API**, supported accounts: this organization only.
   No redirect URI is required for this resource API.
2. Record **Directory (tenant) ID** as `API_ENTRA_TENANT_ID` and
   **Application (client) ID** as `API_ENTRA_CLIENT_ID` privately.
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

Choose the file once below; change `.env_dev` to `.env_test` or `.env_prod` as
needed. Copy the template **only for a new file**, then edit it privately before
loading it. The commands refuse to overwrite an existing configuration.

**PowerShell**

```powershell
$env:ENV_FILE = ".env_dev"
if (-not (Test-Path -LiteralPath $env:ENV_FILE)) {
    Copy-Item -LiteralPath .env_example -Destination $env:ENV_FILE
}
```

**Git Bash**

```bash
export ENV_FILE=.env_dev
if [ ! -e "$ENV_FILE" ]; then
    cp .env_example "$ENV_FILE"
fi
```

1. Fill hosting subscription/`AZURE_TENANT_ID`, API token
   `API_ENTRA_TENANT_ID` (blank defaults to hosting) and API application IDs.
   If using the optional
   step 2 script, fill the tenant first and let it save the API client ID;
   complete the subscription and other settings afterwards.
2. Set the resource group, location, ACR, container environment, container app,
   managed identity and Foundry account names. Use globally unique ACR/AI names.
   Set `AZURE_AI_PROJECT_NAME` to the project to create or reuse, plus
   `AZURE_LOG_ANALYTICS_WORKSPACE_NAME` and `AZURE_APPLICATION_INSIGHTS_NAME`.
   Reused accounts must be kind `AIServices` with `allowProjectManagement=true`;
   OpenAI-only accounts are not automatically upgraded.
3. For an existing resource, enter its exact name and resource group:
   `AZURE_ACR_RESOURCE_GROUP`, `AZURE_ENVIRONMENT_RESOURCE_GROUP`,
   `AZURE_AI_RESOURCE_GROUP`, `AZURE_MONITOR_RESOURCE_GROUP`. Blank means the
   main `AZURE_RESOURCE_GROUP`. A project lives under the chosen Foundry account;
   it does not have a separate resource group.
   Azure resources must belong to the configured subscription and hosting
   tenant. The API resource app registration may instead belong to the D365
   token tenant; it is not an Azure subscription resource.
4. Enter existing **deployment names**, not catalog model names, for
   `MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME` and `MODEL_DEPLOYMENT_NAME`.
   Both must be in the chosen Foundry account and visible through its project.
   External connection-backed deployments are not supported. For new
   deployments select matching OCR/TEXT model name, optional version, SKU and
   capacity from the current catalog; retired/unavailable models cannot be
   provisioned merely because the template names them.
5. New model defaults are suggestions, not promises of current availability.
   The deployer checks the account's live catalog and uses its actual model
   format/version. It stops on ambiguity/unsupported model/SKU/capacity.
   Existing named model deployments are never overwritten.
6. Initially leave `MISTRAL_DOCUMENT_AI_ENDPOINT` and
   `AZURE_AI_PROJECT_ENDPOINT` blank for deployment; fill both from deployment
   output before local runtime testing. Explicit endpoints must match the
   selected account/project. The first is the legacy-named account origin for
   Mistral OCR. The project endpoint has the form
   `https://<subdomain>.services.ai.azure.com/api/projects/<project-name>`.
7. Keep `AZURE_HOSTED=false` for local tests. Deployment sets it to true inside
   the Azure container and supplies the managed identity client ID.
8. These files contain private configuration, **not credentials**. They are
   Git-ignored and excluded from image contexts. Never add keys, secrets,
   passwords, bearer tokens or connection strings. Existing shell variables
   take priority over an explicit runtime `ENV_FILE`. Start a fresh terminal
   when switching environments; repeat the selection and load steps there.

### Load the chosen file into the current shell

After saving the file, run the matching block below in the **same terminal**.
It exports the file's settings to child processes. Later commands use
`$env:ENV_FILE` / `$ENV_FILE` and the loaded resource variables rather than
repeated placeholders. Rerun this block after editing the file; a running API/UI
must also be restarted to pick up changes.

Use the template's `KEY=value` format with full-line `#` comments, not inline
comments. Quote values containing spaces, and do not use shell expressions,
variable interpolation, escape sequences or multiline values. Git Bash sources
the file as shell code: load only your own
trusted configuration, never an unreviewed download. Its `sed` step handles
Windows CRLF line endings.

**PowerShell**

```powershell
if (-not (Test-Path -LiteralPath $env:ENV_FILE -PathType Leaf)) {
    throw "Chosen environment file does not exist."
}
foreach ($line in Get-Content -LiteralPath $env:ENV_FILE -Encoding utf8 -ErrorAction Stop) {
    $line = $line.Trim()
    if (-not $line -or $line.StartsWith("#")) { continue }
    if ($line -notmatch '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        throw "Every setting must use KEY=value syntax."
    }
    $name, $value = $Matches[1], $Matches[2].Trim()
    if ($value.Length -ge 2 -and (
        ($value[0] -eq '"' -and $value[-1] -eq '"') -or
        ($value[0] -eq "'" -and $value[-1] -eq "'")
    )) {
        $value = $value.Substring(1, $value.Length - 2)
    }
    [Environment]::SetEnvironmentVariable($name, $value, "Process")
}
```

**Git Bash**

```bash
if [ -f "$ENV_FILE" ] && [ -r "$ENV_FILE" ]; then
    set -a
    source <(sed 's/\r$//' "$ENV_FILE")
    load_status=$?
    set +a
    test "$load_status" -eq 0
else
    printf 'Chosen environment file is missing or unreadable.\n' >&2
    false
fi
```

Stop if loading reports an error. Empty values remain unset/empty; optional
resource-group fallbacks are resolved by the Python deployer. The deployment
and container wrappers read their explicit `--env-file` directly; loading the
shell is also needed for the Azure CLI and local API/UI examples.

## 4. Sign in and register required resource providers

Sign in using the loaded settings. Stop on any failed command, and confirm the
displayed subscription and tenant before registration or deployment.

**PowerShell**

```powershell
az login --tenant "$env:AZURE_TENANT_ID"
if ($LASTEXITCODE -ne 0) { throw "Azure sign-in failed." }
az account set --subscription "$env:AZURE_SUBSCRIPTION_ID"
if ($LASTEXITCODE -ne 0) { throw "Subscription selection failed." }
az account show --query "{subscription:id,tenant:tenantId}" --output table
```

**Git Bash**

```bash
az login --tenant "$AZURE_TENANT_ID" &&
az account set --subscription "$AZURE_SUBSCRIPTION_ID" &&
az account show --query '{subscription:id,tenant:tenantId}' --output table
```

An authorized administrator can register these **resource providers** (not
PowerShell modules). This is a subscription-level change; no API/runtime
identity should receive registration permissions. Registration is safe to
repeat for an already registered provider. `--wait` waits for completion;
registration can take several minutes.

**PowerShell**

```powershell
$providers = @(
    "Microsoft.App"
    "Microsoft.OperationalInsights"
    "Microsoft.ContainerRegistry"
    "Microsoft.ManagedIdentity"
    "Microsoft.CognitiveServices"
    "Microsoft.Insights"
)
foreach ($provider in $providers) {
    az provider register --namespace "$provider" --subscription "$env:AZURE_SUBSCRIPTION_ID" --wait
    if ($LASTEXITCODE -ne 0) { throw "Provider registration failed: $provider" }
    az provider show --namespace "$provider" --subscription "$env:AZURE_SUBSCRIPTION_ID" --query "{namespace:namespace,state:registrationState}" --output table
    if ($LASTEXITCODE -ne 0) { throw "Provider verification failed: $provider" }
}
```

**Git Bash**

```bash
providers=(
    Microsoft.App
    Microsoft.OperationalInsights
    Microsoft.ContainerRegistry
    Microsoft.ManagedIdentity
    Microsoft.CognitiveServices
    Microsoft.Insights
)
register_providers() {
    local provider
    for provider in "${providers[@]}"; do
        az provider register --namespace "$provider" --subscription "$AZURE_SUBSCRIPTION_ID" --wait || return 1
        az provider show --namespace "$provider" --subscription "$AZURE_SUBSCRIPTION_ID" --query '{namespace:namespace,state:registrationState}' --output table || return 1
    done
}
register_providers
```

Confirm all six show `Registered` before continuing. If registration fails
or remains incomplete, stop and have the subscription administrator resolve it.

## 5. Review, then deploy explicitly

Validate without any Azure call or resource change:

**PowerShell**

```powershell
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE"
```

**Git Bash**

```bash
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE"
```

After reviewing names, roles, costs and model terms, run:

**PowerShell**

```powershell
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE" --apply
```

**Git Bash**

```bash
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE" --apply
```

If updating an existing API is intentional, additionally pass
`--update-existing-app`. **This replaces its runtime environment variables**;
review the existing app first. An existing app in a different environment is
not moved.

If resource discovery fails with **Service Unavailable**, Azure Resource Manager
may return an HTML error page. The Container Apps CLI can then report
`JSONDecodeError` while handling that response; this does not by itself mean your
environment file or deployment JSON is malformed.

The deployer retries read-only `list`, `show`, and explicit REST `GET` commands
for service-unavailable, gateway, or throttling errors (HTTP 429/502/503/504).
It waits 5, 10, then 20 seconds, reports each retry, and stops after four failed
attempts. It never treats a failed lookup as a missing resource or automatically
replays a write command. Permission errors and JSON errors without an explicit
transient service error still stop immediately.

If retries are exhausted, wait and rerun the same deployment command, keeping
`--update-existing-app` when intentionally updating an existing API. Earlier
steps may already have created resources; review them rather than deleting the
app to bypass the update safeguard. Persistent failures warrant checking Azure
Service Health and your network/proxy connectivity to Azure Resource Manager.

### Optional Container Apps Express (preview)

The default remains standard Container Apps, using **Workload Profiles** for a
new environment. Add **`--express`** to host the same FastAPI API image in
**Azure Container Apps Express** instead. This changes Azure hosting, not the
Python API framework. Install the pinned **`containerapp` extension `1.3.0b5`**
from section 1 first.

After loading the chosen environment file, review the Express plan and then,
only after approving resource names, costs and preview limitations, apply it:

**PowerShell**

```powershell
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE" --express
# Only after reviewing the plan:
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE" --express --apply
```

**Git Bash**

```bash
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE" --express
# Only after reviewing the plan:
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE" --express --apply
```

Without `--apply`, Express planning still makes no Azure calls. With `--apply`,
a missing named environment is created with `--environment-mode Express`.
An existing named environment must already be Express; the script never converts
a shared standard environment. Conversely, an existing Express environment
requires explicit `--express` opt-in.

If your selected environment/app is already standard, choose new
`AZURE_CONTAINERAPP_ENVIRONMENT` and `AZURE_CONTAINERAPP_NAME` values for an
Express deployment. For an existing Express API, also supply
`--update-existing-app` deliberately. Its existing environment must match;
the script does not move apps between environments or silently fall back to
standard hosting.

The production image build, private ACR pull with a **user-assigned managed
identity**, Foundry project/model checks, Entra bearer/app-role protection,
port 8000, scale 0..2 and direct Application Insights SDK export are unchanged.
No registry password, system-assigned identity, Easy Auth or platform-managed
OpenTelemetry agent is introduced.

Express uses single-revision **rolling updates**, not traffic splitting,
deployment labels or custom revision suffixes. Review its current
[feature and region availability](https://learn.microsoft.com/azure/container-apps/express-overview)
before opting in; Sweden Central is currently listed. No region is changed
automatically. Platform-managed OpenTelemetry agents, Easy Auth, Dapr,
workload profiles and other standard-only features are not prerequisites for
this application's in-process authentication and telemetry.

### Shared deployment behavior

For either hosting mode, the script:

1. Confirms the configured subscription tenant; lists resources before deciding
   what is missing. A permission/network failure is not treated as "not found".
2. Reuses named resources or creates missing groups, Foundry account/project,
   model deployments, Log Analytics workspace, workspace-based Application
   Insights, RBAC-only ACR, user-assigned identity, Container Apps environment
   and API, using the selected standard/Express hosting mode. Existing
   projects/deployments are not overwritten.
3. Disables local authentication on a **new** AI account. It does not silently
   alter authentication on an existing shared AI account.
4. Assigns **AcrPull** on ACR, **Cognitive Services User** plus
   **Cognitive Services OpenAI User** on the Foundry account, **Foundry User**
   on the project, and **Monitoring Metrics Publisher** on Application Insights
   to the API identity. Subscription Contributor is not a runtime role.
5. Builds the production API image with ACR Tasks and pulls with managed
   identity. No Docker/Podman daemon is required for this cloud build.
6. Configures HTTPS external ingress to the API, scale 0..2, and the identity.
   Injects `AZURE_TENANT_ID` for hosting and `API_ENTRA_TENANT_ID` for incoming
   API JWT validation (defaulting to the hosting tenant).
   Business endpoints remain bearer/role protected. The environment is created
   without a Container Apps platform-log destination: the API SDK exports
   request/dependency telemetry directly to Application Insights, without
   workspace keys. Container Apps console/system logs are not collected by
   this SDK; configure approved platform diagnostics separately if needed.
7. Prints the API URL, account/project endpoints and Application Insights
   resource ID, but not its connection string, then verifies health.
   **Health is not an extraction/authentication/telemetry acceptance test**.

### Inspect model availability without deploying

The deployer validates **new** model deployments against the selected account's
live catalog, not just a regional availability page or a working endpoint in
another account. A model name absent from that catalog is reported separately
from version/SKU ambiguity. Existing inference access does not guarantee that a
new deployment of the same model can be created.

After loading the chosen environment file, inspect the exact OCR model entry
with these read-only commands:

**PowerShell**

```powershell
$aiGroup = if ($env:AZURE_AI_RESOURCE_GROUP) { $env:AZURE_AI_RESOURCE_GROUP } else { $env:AZURE_RESOURCE_GROUP }
az cognitiveservices account list-models --name "$env:AZURE_AI_ACCOUNT_NAME" --resource-group "$aiGroup" --subscription "$env:AZURE_SUBSCRIPTION_ID" --query "[?name=='$env:OCR_MODEL_NAME'].{name:name,version:version,format:format,lifecycle:lifecycleStatus,skus:skus[].name}" --output json
```

**Git Bash**

```bash
aiGroup="${AZURE_AI_RESOURCE_GROUP:-$AZURE_RESOURCE_GROUP}"
az cognitiveservices account list-models --name "$AZURE_AI_ACCOUNT_NAME" --resource-group "$aiGroup" --subscription "$AZURE_SUBSCRIPTION_ID" --query "[?name=='$OCR_MODEL_NAME'].{name:name,version:version,format:format,lifecycle:lifecycleStatus,skus:skus[].name}" --output json
```

An empty `[]` means the model name is not listed for the chosen account; changing
only capacity or reloading the same settings will not add that catalog entry.
Check the account/resource group and approval for a currently offered model.
The deployer never silently substitutes another model, SKU or version, or guesses
the provider's model format.

To reuse a working OCR deployment, set `MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME` to
its exact **deployment name**, with `AZURE_AI_ACCOUNT_NAME` and
`AZURE_AI_RESOURCE_GROUP` identifying the account that actually hosts it.
Existing named deployments are checked for successful provisioning and reused
without requiring a new catalog deployment. Do not copy a deployment name from
another account without updating the full account/project configuration.

### Optional: assign runtime and local installer permissions

After the named resources and the API's user-assigned managed identity exist,
use `scripts.assign_permissions` to configure the identity and the **currently
signed-in human installer** for local API/Streamlit execution. Complete step 2
and fill the chosen environment file first. The normal deployment already
assigns the managed identity's runtime roles; this helper can reapply them
idempotently and adds the installer's local permissions.

The commands below are the **same-tenant** convenience path. For separate
tenants, run them with **`--runtime-only`** in the hosting subscription: this
resolves resources and grants only the API managed identity's five Azure role
assignments, with no user lookup, Graph calls or API app-role assignment.
Assign D365 users' API roles with `scripts.entra_setup --user-object-id` in
`API_ENTRA_TENANT_ID` separately. The helper refuses a combined cross-directory
grant. A user running the API locally still needs hosting-tenant Foundry roles
assigned by that tenant's administrator; a user running only Streamlit against
the hosted API needs only D365-tenant API access.

The operator must already be allowed to assign Azure roles at the listed
resource scopes, for example **Role Based Access Control Administrator**, and
to assign the API application role in Entra. These are prerequisites, not
permissions the script grants itself. If directory administration is separate,
have that administrator assign the installer's API role with step 2's explicit
`--user-object-id` option first.

**PowerShell**

```powershell
.\.venv\Scripts\python -m scripts.assign_permissions --env-file "$env:ENV_FILE"
.\.venv\Scripts\python -m scripts.assign_permissions --env-file "$env:ENV_FILE" --apply
```

**Git Bash**

```bash
./.venv/Scripts/python -m scripts.assign_permissions --env-file "$ENV_FILE"
./.venv/Scripts/python -m scripts.assign_permissions --env-file "$ENV_FILE" --apply
```

The default is an offline plan with no cloud calls or file changes. `--apply`
verifies the tenant, resolves the signed-in user and all existing target
resources before granting anything, then creates only missing assignments:

| Principal | Permission | Scope |
|---|---|---|
| API managed identity | AcrPull | Chosen ACR |
| API managed identity and installer | Cognitive Services User; Cognitive Services OpenAI User | Chosen Foundry account |
| API managed identity and installer | Foundry User | Chosen Foundry project |
| API managed identity | Monitoring Metrics Publisher | Chosen Application Insights |
| Installer | QuoteIntake.Invoke | API enterprise application, not Azure subscription IAM |

With `--runtime-only`, only rows for **API managed identity** apply; no installer
roles are assigned. Before this step or deployment, sign back into
`AZURE_TENANT_ID` and select `AZURE_SUBSCRIPTION_ID` after any D365-directory setup.

Role lookups stay scoped to each target resource. The helpers do not combine
`--all` with `--scope`; Azure CLI rejects that combination.
Entra `az ad` commands are tenant-scoped and must not receive `--subscription`.
If an older helper stops at `ad signed-in-user show` with
`unrecognized arguments: --subscription`, it failed before assigning the
installer's API role. Use the corrected helper and rerun the `--apply` command
above; do not broaden permissions to fix that CLI argument error.

It **saves the resolved managed identity client ID to `AZURE_CLIENT_ID` in the
chosen environment file**. Reload that file in every shell and leave
`AZURE_HOSTED=false` for local execution: local Python continues using the
signed-in Azure CLI user, not the managed identity. A nonblank `AZURE_CLIENT_ID`
that points to a different identity stops the script for review rather than
silently changing the target.

No resources/identities are created, existing grants are not removed, and the
installer is not given subscription-wide Contributor/Owner, AcrPull or telemetry
publishing access. The API's runtime identity does not call this API itself, so
it does not need `QuoteIntake.Invoke`; separately approved app-only callers do.
Streamlit calling only the hosted API needs just that API role/scope; this
helper deliberately grants the additional model/project roles for running the
API locally.

Wait for Azure/Entra propagation and refresh sign-in/tokens before synthetic
acceptance tests. A service-principal-only login cannot substitute for the
human installer. Permission or lookup failures stop explicitly; partial
successful assignments are retained and can be completed by rerunning.

### Foundry governance boundary

The application requires a project; there is no direct-account-only fallback.
Before each model call it checks `/deployments/<name>` through that project's
endpoint using an `https://ai.azure.com/.default` token. Missing permissions,
missing deployments, and connection-backed aliases fail before document content
is sent. Classification and text extraction then use the project's `/openai/v1/responses` with
`store=false`. Mistral OCR uses the parent account's
`/providers/mistral/azure/ocr` endpoint with a Cognitive Services token.

Projects share their parent account's model deployments and quotas; this check
is not an exclusive project-level model-access boundary. Use separate Foundry
accounts for stronger environment isolation. Power Automate classification calls
the protected API's `/tools/classify`, not a model endpoint, and inherits the
same checks. The API controls its deployment through `MODEL_DEPLOYMENT_NAME`.
Flow connection users need the API role/scope, not direct Foundry inference roles.
The native OCR provider route is on the Azure Foundry parent account; it is not
an external model endpoint or a project-level Responses route.

### Application Insights configuration

New Log Analytics workspaces use the `PerGB2018` SKU and 30-day retention; review
ingestion costs and retention before applying. New Application Insights
resources use that workspace and disable local authentication. Reused
Application Insights must already use the selected workspace and disable local
authentication; the deployer stops rather than reconfiguring a shared resource.

The API receives `APPLICATIONINSIGHTS_CONNECTION_STRING` from the resource at
deployment time. It is a routing identifier, not an authentication fallback:
export uses managed identity and **Monitoring Metrics Publisher**. Keep it out
of source and private env files. Hosted startup fails if routing is missing.
Local runs leave export disabled unless explicitly configured by an operator.

Telemetry includes matched route, method, status, duration, model deployment,
project and dependency outcome, with trace-context propagation to Foundry.
Automatic HTTP/GenAI instrumentation, live metrics and offline telemetry storage
are disabled. Raw URLs/queries, headers/tokens, documents/base64, prompts,
extracted values and exception text are not captured by the manual spans.
Only the API's sanitized application logger is exported. Do not enable
prompt/content capture without a separate governance review. This does not
configure Foundry service-side diagnostic/prompt logging or Container Apps
platform-log collection.

The script refuses admin-enabled ACR and ABAC-enabled ACR rather than silently
weakening or changing a shared registry. For this simple deployer choose an
RBAC registry with ARM-token authentication enabled, or ask the administrator
to adapt scoped ABAC Tasks/repository roles deliberately. Enable a registry's
ARM-token authentication only after reviewing its policy:

**PowerShell**

```powershell
az acr config authentication-as-arm show --registry "$env:AZURE_ACR_NAME" --subscription "$env:AZURE_SUBSCRIPTION_ID"
# Only after reviewing the policy and the preceding output:
az acr config authentication-as-arm update --registry "$env:AZURE_ACR_NAME" --subscription "$env:AZURE_SUBSCRIPTION_ID" --status enabled
```

**Git Bash**

```bash
az acr config authentication-as-arm show --registry "$AZURE_ACR_NAME" --subscription "$AZURE_SUBSCRIPTION_ID"
# Only after reviewing the policy and the preceding output:
az acr config authentication-as-arm update --registry "$AZURE_ACR_NAME" --subscription "$AZURE_SUBSCRIPTION_ID" --status enabled
```

RBAC propagation may require several minutes. On failure inspect the reported
step, correct the cause and rerun. Existing resources are retained. The script
does not perform destructive rollback.

## 6. Verify real inference and the flow connection

1. Put the displayed account and project endpoints into the private environment
   file.
   Set `API_URL` to the deployed HTTPS origin for testing the hosted API.
   Reload the file into each testing terminal after saving these changes.
2. Use [the local testing guide](local-testing.md). For local API execution,
   use the optional permissions script above, or give the signed-in developer
   **Cognitive Services User** and
   **Cognitive Services OpenAI User** on the Foundry account and **Foundry User**
   on its project. Local Streamlit calling
   the hosted API needs only the API scope/role, not model RBAC.
3. Upload only a small synthetic document. Test OCR text, native structured
   OCR and multi-document extraction; inspect all returned fields.
4. Verify no token -> 401, malformed/wrong tenant/audience -> 401, valid token
   without role/scope -> 403, properly assigned user -> success.
5. Finish the Power Automate connection/import tests before enabling any flow.
   Reused deployments must actually support Mistral structured OCR and OpenAI
   Responses with JSON output. A matching deployment name is not proof of
   capability.
6. After a synthetic hosted request, open the printed Application Insights
   resource -> **Logs**. Allow ingestion/RBAC propagation time and verify
   request and dependency traces, including an intentional failure. For example:

   ```kql
   requests
   | where timestamp > ago(1h)
   | summarize requests=count(), failures=countif(success == false) by bin(timestamp, 5m)
   ```

   Inspect `dependencies` for `foundry.ocr` / `foundry.responses` and correlate
   using `operation_Id`. Confirm no document, prompt, token or private query
   content appears. Missing telemetry is a failed acceptance check, not proof
   that no requests/errors occurred. Check the identity's ingestion role and
   outbound access to Azure Monitor.

## 7. Stop or roll back safely

Stop local containers using the local guide. For standard Container Apps,
inspect revisions and route traffic back to a previously known-good revision if
necessary. Express uses rolling updates without traffic splitting: restore a
known-good image/source through an approved redeployment instead. Do not
delete a shared resource group, reused Foundry account/project, monitoring
workspace/Application Insights or registry. Remove only
newly created, reviewed resources and their dedicated role assignments through
your normal change process.

References:
[managed identity image pull](https://learn.microsoft.com/azure/container-apps/managed-identity-image-pull),
[Container Apps Express CLI quickstart](https://learn.microsoft.com/azure/container-apps/deploy-express-cli),
[AI account model catalog](https://learn.microsoft.com/rest/api/aiservices/accountmanagement/accounts/list-models),
[Foundry projects](https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/2025-06-01/accounts/projects),
[Foundry endpoints and SDKs](https://learn.microsoft.com/azure/foundry/how-to/develop/sdk-overview),
[Azure Monitor Python configuration](https://learn.microsoft.com/python/api/azure-monitor-opentelemetry/azure.monitor.opentelemetry),
[Graph application setup](https://learn.microsoft.com/graph/api/application-update),
[Graph API role assignments](https://learn.microsoft.com/graph/api/serviceprincipal-post-approleassignedto),
[Entra application roles](https://learn.microsoft.com/entra/identity-platform/howto-add-app-roles-in-apps).
