# AI Quote Intake Hub

A neutral, passwordless Azure deployment of an Azure AI Foundry based document classification and OCR to Json API with a local Streamlit UI based tester
derived from challenges 4 and 5 in https://github.com/microsoft/claims-processing-hack , plus rebuildable Dynamics 365/Dataverse solution
source for email classification and insurance schedule extraction.

## Follow these guides in order

1. [Azure and Microsoft Entra setup and API container deployment](docs/azure-runbook.md):
   prepare a private `.env_dev` (or `.env_test`, `.env_prod`), reuse named
   resources, create missing resources, and **deploy the API container to Azure**
   using [runbook step 5](docs/azure-runbook.md#5-review-then-deploy-explicitly)
   ([commands below](#deploy-the-api-container-to-azure)). Optional scripts can
   [automate Entra setup](docs/azure-runbook.md#option-a-automate-the-app-registration)
   and [assign managed-identity/local-user permissions](docs/azure-runbook.md#optional-assign-runtime-and-local-installer-permissions).
   Their `--apply` runs save resulting IDs into the chosen environment file.
2. [Local API and Streamlit testing](docs/local-testing.md):
   run Python directly, or use **Podman or Docker Desktop** with the same images
   and commands. No Compose dependency. To keep the API in Azure and run only
   the tester locally, follow [Test local Streamlit against the Azure API](#test-local-streamlit-against-the-azure-api).
3. [D365 / Power Apps / Power Automate runbook](docs/power-platform-runbook.md):
   import the sanitized candidate, configure signed-in connections, validate
   email classification/OCR, publish the model-driven app, and enable only
   the flows you have tested.
   For the shortest complete path, use the
   [minimal D365 end-to-end runbook](docs/d365-e2e-minimal.md): shared mailbox,
   classification/OCR, mock quote API, CSR correction/review, and D365 send.
4. [Export assessment](docs/solution-export-assessment.md):
   what the original export actually contains, what changed, and what still
   requires target-environment verification.

See [validation results and limits](docs/validation.md) before activation.

### Same-tenant or separate-tenant D365

Both topologies are supported. `AZURE_TENANT_ID` identifies the Azure/Foundry
hosting directory. Optional `API_ENTRA_TENANT_ID` selects the one directory whose
tokens the API accepts; blank preserves the same-tenant default. For separate
tenants, register the resource API in the D365 users' directory and configure
that registration's `API_ENTRA_CLIENT_ID`; keep Foundry and the container's managed
identity in the hosting directory. See the [D365 tenant matrix and migration gates](docs/power-platform-runbook.md#choose-the-tenant-topology-first).
No secret or direct-model connection is needed. Changing the issuer of a running
API requires an explicit redeployment and a review of existing callers.
To preserve an existing Streamlit API and sign-in unchanged, use the
[separate D365 test API procedure](docs/power-platform-runbook.md#preserve-an-existing-streamlit-deployment)
instead of switching that API's issuer. Both API instances can reuse the same
approved Foundry resources.

### Command shells and environment selection

The guides provide matching **PowerShell** and **Git Bash on Windows** commands.
Run them from the repository root and use one shell's block at a time. Git Bash
uses `.venv/Scripts/python` for a Windows virtual environment.

For Azure commands and local API/UI testing, first choose a private `.env_dev`,
`.env_test` or `.env_prod` and
[load it into the current shell](docs/azure-runbook.md#3-create-one-private-configuration-file-per-environment).
The guides then use `$env:ENV_FILE` / `$ENV_FILE` and the loaded settings, including
tenant, subscription and registry names. Repeat the load step in every new
terminal and after edits; use a fresh terminal when switching environments.
Offline tests and solution packaging below do not need an environment file or
Azure sign-in.

## Deploy the API container to Azure

**"Step 5" is in the Azure runbook, not this README's guide list.** It is the
[Review, then deploy explicitly](docs/azure-runbook.md#5-review-then-deploy-explicitly)
section of guide 1 above.

First complete **steps 1-4 of the Azure runbook**, including installing dependencies,
configuring Entra, loading your private environment file into the current shell,
and signing in to Azure. From the repository root, use **one** shell's block below.
Run the preview first, review names, roles, costs and model terms, then run the
`--apply` command only when ready to deploy.

**PowerShell**

```powershell
# Preview only: no Azure calls or resource changes.
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE"

# After reviewing the preview: build and deploy to Azure.
.\.venv\Scripts\python -m scripts.deploy --env-file "$env:ENV_FILE" --apply
```

**Git Bash on Windows**

```bash
# Preview only: no Azure calls or resource changes.
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE"

# After reviewing the preview: build and deploy to Azure.
./.venv/Scripts/python -m scripts.deploy --env-file "$ENV_FILE" --apply
```

The apply command builds the production API image in **Azure Container Registry**
using ACR Tasks and deploys it to **Azure Container Apps**, creating or reusing the
required resources. No local Docker/Podman daemon is required for this cloud build.
The local API/UI testing guide does **not** deploy the container to Azure.

To intentionally update an existing API, also add `--update-existing-app` to the
apply command. **This replaces its runtime environment variables**; review the
existing app first.

API hosting defaults to standard Container Apps. The optional
[`--express` deployment mode](docs/azure-runbook.md#optional-container-apps-express-preview)
uses Container Apps Express with the same API image, managed identity, Foundry
governance and Application Insights. Its CLI extension prerequisite is documented
once in the Azure runbook.

## Test local Streamlit against the Azure API

This runs **only Streamlit on your computer**; requests go to the deployed Azure
API. Do not start a local API or rebuild/redeploy the container for this test.

1. Complete deployment above and note its printed `API_URL`. In a terminal at
   the repository root, [select and load your private environment file](docs/azure-runbook.md#3-create-one-private-configuration-file-per-environment).
   Use the [installed virtual environment/dependencies](docs/azure-runbook.md#1-prepare-access-and-tools).
   Your signed-in user needs the API's `QuoteIntake.Invoke` app role and delegated
   `access_as_user` consent. The configured `API_ENTRA_CLIENT_ID` must identify
   that deployed API; the local UI user does not need Foundry inference roles.
2. Replace `https://<deployed-api-hostname>` below with that deployment's HTTPS
   origin (not an endpoint path). Run **one** shell's block. `AZURE_HOSTED=false`
   keeps the local UI on Azure CLI authentication; the Azure API still uses its
   own managed identity.

   **PowerShell**

   ```powershell
   $env:AZURE_HOSTED = "false"
   $env:API_URL = "https://<deployed-api-hostname>"
   $apiTenant = if ($env:API_ENTRA_TENANT_ID) { $env:API_ENTRA_TENANT_ID } else { $env:AZURE_TENANT_ID }
   az login --tenant "$apiTenant" --allow-no-subscriptions
   if ($LASTEXITCODE -ne 0) { throw "Azure sign-in failed." }
   if ((Invoke-RestMethod -Uri "$env:API_URL/health" -ErrorAction Stop).status -ne "healthy") {
       throw "Deployed API health check failed."
   }
   .\.venv\Scripts\python -m streamlit run ui\app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
   ```

   **Git Bash on Windows**

   ```bash
   export AZURE_HOSTED=false
   export API_URL="https://<deployed-api-hostname>"
   apiTenant="${API_ENTRA_TENANT_ID:-$AZURE_TENANT_ID}"
   az login --tenant "$apiTenant" --allow-no-subscriptions &&
   curl --fail --show-error --silent "$API_URL/health" &&
   ./.venv/Scripts/python -m streamlit run ui/app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
   ```

3. Open **http://127.0.0.1:8501** and confirm the displayed **API:** origin is
   your Azure API. Try **OCR Text** with a small synthetic PDF/PNG/JPEG, then
   test the other tabs with synthetic documents and a neutral schema. Confirm
   the returned text/JSON, not just HTTP status. `/health` is anonymous: a healthy
   response alone does **not** verify API authorization or model inference.
   HTTP 401/403 requires correcting sign-in, API audience, consent or role
   assignments, not adding a key. For **HTTP 403**, follow the
   [API authorization troubleshooting steps](docs/local-testing.md#http-403-from-the-hosted-api);
   deployment does not automatically assign the local tester's user an API role.

### Extraction sequence and document/output view

**Claims Processing**, **Document Extraction**, and **Structured OCR** use two
API steps: OCR to text, then the configured Foundry JSON extractor with the target
schema. Structured OCR accepts one document and uses `/extract`; Document
Extraction accepts multiple documents. The JSON step uses the project's
Responses API, not a separately registered agent. The native `/ocr_json` and
`/tools/ocr_json` endpoints remain single-call Mistral annotation APIs for other
callers.

All four tabs show the input document on the **left** and output on the **right**
in independently scrollable panels. PDF and image previews stay local to
Streamlit; for multiple uploads, **Preview document** changes only the preview,
not the set of documents submitted for processing.

Existing virtual environments need the PDF preview extra:

**PowerShell**

```powershell
.\.venv\Scripts\python -m pip install -r ui\requirements.txt
```

**Git Bash on Windows**

```bash
./.venv/Scripts/python -m pip install -r ui/requirements.txt
```

Restart Streamlit after installing the extra.

### Extraction confidence

Every successful structured response adds confidence metadata **outside**
`data`, so the extracted data still conforms to the requested schema:

- `confidence.score`: the JSON extractor's self-assessed confidence, from 0 to
  1, with `source: model_self_reported` and `calibrated: false`.
- `ocr_confidence.score`: the mean provider-reported page confidence across all
  input pages, with its minimum token score and scored/total page counts.
- OCR Text returns provider recognition metadata in `confidence` instead,
  because it does not run JSON extraction.

Each Streamlit output panel displays the applicable scores as percentages.
Model self-assessment is **not calibrated accuracy or underwriting approval**;
OCR recognition confidence does not establish that the extracted meaning is
correct. Missing provider scores show **N/A**, not a fabricated percentage.
The motor-fleet schema's existing item/overall scores remain deterministic
**field completeness**, separate from these new model/provider scores.

### Check the configured API's health

Click **Check API health** in Streamlit's sidebar. It sends an anonymous
`GET /health` to the **active, applied API URL**, with a 15-second timeout and no
redirect following. A green result requires HTTP 200 and JSON `status: healthy`;
timeouts, connection failures and unexpected responses show explicit errors.
Changing the API URL clears the previous health result.

This checks API reachability only, **not** bearer authorization, Foundry
permissions or model inference. A healthy API can still return HTTP 502 for
extraction; see [502 troubleshooting](docs/local-testing.md#http-502-with-a-healthy-api).

### Change the API URL without restarting Streamlit

In the sidebar, open **API configuration**, enter **API URL**, then click
**Apply API URL**. All four tabs use the new origin for subsequent requests;
previous results are cleared so they cannot be confused with the new API's
results. The change lasts for this browser session only: it does not edit your
private environment file, process environment, or other browser sessions.
`API_URL` remains the startup default.

Use only a trusted API: it receives the server identity's bearer token and
uploaded documents. URLs must be HTTPS origins with no path, query, fragment or
embedded credentials; HTTP is allowed only for localhost/loopback testing.
Invalid entries show an error without replacing the active URL; the last applied
API stays active and the tabs retain their inputs. This setting
does not switch tenant, API client ID or identity. To test a different identity
configuration, restart with the appropriate private environment settings.
Keep this development UI bound to loopback; it is not per-browser authentication.

## Fictional demonstration schedules

The [data](data/) folder contains original, clearly marked synthetic PDFs:

- [Commercial property schedule](data/01_commercial_property_schedule.pdf): five pages, one industrial location with three building items, contents, stock, business interruption, liability, premiums and endorsements.
- [Commercial motor fleet schedule](data/02_commercial_motor_fleet_schedule.pdf): six pages, 12 vehicles, asset identifiers, garaging, cover limits, excesses and premiums.
- [Combined property and motor schedule](data/03_combined_property_and_motor_schedule.pdf): six pages, two property locations, six vehicles and a dated midterm endorsement with pro-rata premium arithmetic.

All entities, addresses, identifiers and amounts are fictional. These documents
provide no insurance cover or legal/tax advice. Use the commercial-property
schema for the property sample and the motor-fleet schema for the fleet sample.
The combined document needs a suitable multi-location/combined schema to
extract all sections; a single-location schema will not capture the whole schedule.

## Included

| Location | Purpose |
|---|---|
| `api/` | FastAPI OCR, structured extraction, mandatory Foundry project checks and content-free telemetry |
| `ui/` | Streamlit tester: claims, multi-document extraction, structured OCR and OCR text |
| `schemas/` | Neutral JSON Schemas; no customer documents |
| `data/` | Three comprehensive fictional property/vehicle schedule PDFs for testing and demonstrations |
| `power-platform/source/` | Unmanaged solution XML/XAML/flow JSON: app, tables, forms, views and BPF |
| `power-platform/scripts/` | Deterministic source-to-ZIP packer and local archive sanitizer |
| `scripts/` | Opt-in Entra setup, scoped identity permissions, Azure deployment and Podman/Docker tools |
| `tests/` | Offline authentication, API, UI, packaging and deployment-command tests |

## Architecture overview

```mermaid
flowchart TB
    email["Incoming email"] --> inbox

    subgraph platform ["Dynamics 365 / Power Platform"]
        inbox["Dataverse Email"] --> flows["Power Automate flows<br/>Classification and schedule extraction"]
        flows --> records["Dataverse<br/>Quote Intake and Schedule Items"]
        records --> review["Model-driven app<br/>Human review"]
    end

    tester["Local Streamlit tester"] -->|"Entra ID token + uploads"| api
    flows -->|"Entra ID connection<br/>Classification + JSON/base64 OCR"| api

    subgraph azure ["Azure API hosting and observability"]
        api["FastAPI on Azure Container Apps<br/>Standard or Express; managed identity"]
        api -.->|"Content-free request/dependency telemetry"| insights["Application Insights"]
        insights --> logs["Log Analytics workspace"]
    end

    subgraph foundry ["Microsoft Foundry parent account"]
        ocr["Mistral OCR deployment<br/>OCR text or structured JSON"]
        subgraph project ["Foundry project"]
            registry["Deployment registry"]
            responses["Responses API<br/>Email classification + schema-based extraction"]
        end
    end

    api -.->|"Check membership before every model call"| registry
    api -->|"OCR provider endpoint"| ocr
    api -->|"Email or OCR text + JSON Schema"| responses
```

API results return to the calling flow or tester; flows persist the extracted
records in Dataverse. All model calls go through the API and require the Foundry
project registry check; flows and the tester never call model endpoints directly.
Native Mistral OCR uses the parent Azure Foundry account's provider route, not
an external Mistral endpoint; it is not a project Responses operation.
Packaged flows remain **OFF and guarded** until
the [Power Platform runbook](docs/power-platform-runbook.md) is completed.

### Authentication, not keys

- Every business endpoint requires a tenant-specific Microsoft Entra v2 token
  and the `QuoteIntake.Invoke` app role. Delegated tokens also need
  `access_as_user`. `/health` and its `/` alias are anonymous; API documentation
  routes are disabled.
- Local Python uses Azure CLI sign-in. Local containers have an isolated Azure
  CLI sign-in volume. Azure-hosted API uses managed identity and Azure RBAC.
- Every model operation checks the configured Foundry project's deployment
  registry before sending email/document content. Classification and text
  extraction use its Responses endpoint; Mistral OCR uses the same parent
  Foundry resource's provider endpoint.
- Hosted request/dependency telemetry goes to workspace-based Application
  Insights using managed identity. Local authentication is disabled on new
  Application Insights resources; no telemetry credential belongs in an env file.
- Power Automate uses a signed-in **HTTP with Microsoft Entra ID** connection
  to the custom API for classification and OCR. Only the API identity needs
  Foundry inference RBAC; flow users need API access and Dataverse roles.
  Premium licensing and consent are required.
- No API-key fallback, client-secret credential, anonymous extraction option,
  storage key or committed environment-specific configuration.

## Important limits

The Dynamics 365 / Power Apps / Power Automate solution export (the package containing tables, the model-driven app, and automated flows) is **not safe to use as-is**. contains a model-driven app, not a canvas app. All packaged flows remain **OFF and guarded**
until the receiving administrator finishes the runbook. Source is rebuildable;
successful XML/JSON tests do not certify a Dataverse import.

OCR now includes `/tools/ocr_json`, a JSON/base64 adapter for Power Automate's
text-only HTTP connector. It shares native processing with multipart `/ocr_json`.
Both preserve `{success, data, error}` and add confidence metadata outside
`data`. The flow source is wired to that adapter. Power Automate tool actions
send `Accept: text/plain` so the connector preserves required null-valued fields,
then parse the unchanged JSON text with strict schemas. Deploy the updated API
first; default JSON responses and Streamlit behavior are unchanged.

Extraction preserves the OCR-then-schema workflow using Entra-authenticated
Foundry REST calls. Deployment creates or reuses a project under an
`AIServices` Foundry account with project management enabled. Both models must
be deployments of that parent account and visible through the project; external
connection-backed deployments are rejected. No per-request agent lifecycle or
blob-upload bridge is used, and extraction Responses set `store=false`.

Projects are not exclusive model/quotas boundaries: their parent account hosts
the deployments. Use a dedicated Foundry account when account-level isolation
is required. Classification uses the API's configured `MODEL_DEPLOYMENT_NAME`;
clients cannot choose a model, endpoint, or system prompt.

Existing installations must redeploy the API and rebuild the classifier action
to POST `/tools/classify` with `{email_text}` using `qih_http_api`. Parse the
`{success, data, error}` envelope instead of raw Responses output. Retire the
old direct classifier connection; legacy classifier solution variables/references
remain only for import compatibility and are unused.

Existing private environment files need `AZURE_AI_PROJECT_NAME`,
`AZURE_AI_PROJECT_ENDPOINT`, `AZURE_LOG_ANALYTICS_WORKSPACE_NAME`, and
`AZURE_APPLICATION_INSIGHTS_NAME`; see [Azure setup](docs/azure-runbook.md).
The deployer injects the Application Insights routing string at runtime, never
printing it or adding it to the private configuration template.

The included quote/send flows are demonstration source, not a production
underwriting or approval system. Production approval, deduplication and send
authorization must be completed as described in the runbook. Never enable the
send flow merely because an import succeeded.

## Verify and rebuild

After [creating the virtual environment and installing dependencies](docs/azure-runbook.md#1-prepare-access-and-tools):

**PowerShell**

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python power-platform\scripts\package_solution.py pack --output power-platform\build\AIQuoteIntakeHub_unmanaged.zip
```

**Git Bash**

```bash
./.venv/Scripts/python -m pytest -q
./.venv/Scripts/python power-platform/scripts/package_solution.py pack --output power-platform/build/AIQuoteIntakeHub_unmanaged.zip
```

The original repository, history, environment files, raw export, customer
documents, screenshots and Terraform state are intentionally excluded.
Preserve the [MIT license](LICENSE) when redistributing.
