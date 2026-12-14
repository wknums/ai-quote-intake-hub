# Test outside Dynamics 365

Complete Entra setup and fill a private `.env_dev` as described in
[Azure setup](azure-runbook.md) first. Use synthetic documents only.

## Choose and load the environment in each terminal

Commands below include **PowerShell** and **Git Bash on Windows** alternatives.
Run from the repository root. Before any environment-dependent command, use
[Azure setup's file-selection and shell-loading blocks](azure-runbook.md#3-create-one-private-configuration-file-per-environment)
to choose `.env_dev`, `.env_test` or `.env_prod` and load it into that terminal.
For direct Python execution, also use the virtual environment and dependencies
installed in [Azure setup](azure-runbook.md#1-prepare-access-and-tools).

Use the same selected file in both the API and UI terminals. Setting `ENV_FILE`
alone does not refresh settings already loaded into the shell. After editing the
file, reload it in each terminal and restart the API/UI. Start a fresh terminal
when switching environments to avoid stale settings. Build/smoke commands do
not require an environment file or sign-in.

Existing env files now also need `AZURE_AI_PROJECT_NAME` and
`AZURE_AI_PROJECT_ENDPOINT`. Both model deployments must be visible in that
project and hosted by its parent Foundry resource, not external connections.
The signed-in API developer/container identity needs **Foundry User** on the
project in addition to the account inference roles in Azure setup.

For the user performing installation, the optional
[permissions script](azure-runbook.md#optional-assign-runtime-and-local-installer-permissions)
assigns those model/project roles plus the API's `QuoteIntake.Invoke` role.
Run it after Azure resources exist, then reload the environment file and refresh
sign-in/tokens. Its saved `AZURE_CLIENT_ID` does not change local credential
selection while `AZURE_HOSTED=false`.

For separate D365/hosting directories, `API_ENTRA_TENANT_ID` selects the D365
token tenant, defaulting to `AZURE_TENANT_ID` when blank. Local API inference
uses Azure CLI in the **hosting** tenant; local Streamlit acquires its API token
in the **API token** tenant. Sign in interactively to each required directory,
using `--allow-no-subscriptions` for a D365 directory without Azure subscriptions.
Do not grant D365-only UI users Foundry roles. The combined permissions helper
is same-tenant only; use `--runtime-only` for hosting managed-identity roles
and assign API user roles separately in the token directory. A hosting-tenant
managed identity cannot call an API registered in another directory, so hosted
Streamlit in that configuration fails explicitly; local delegated Streamlit is
the supported tester. The API's hosted Foundry identity is unaffected.

Application Insights export is off for local Python and local containers by
default; the hosted API receives its routing setting and ingestion identity
role from deployment. When Streamlit targets the hosted API, inspect its
Application Insights request/dependency traces as part of acceptance.

## Option A: run Python directly

After loading the file in the first terminal:

**PowerShell**

```powershell
az login --tenant "$env:AZURE_TENANT_ID"
if ($LASTEXITCODE -ne 0) { throw "Azure sign-in failed." }
az account set --subscription "$env:AZURE_SUBSCRIPTION_ID"
if ($LASTEXITCODE -ne 0) { throw "Subscription selection failed." }
.\.venv\Scripts\python -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**Git Bash**

```bash
az login --tenant "$AZURE_TENANT_ID" &&
az account set --subscription "$AZURE_SUBSCRIPTION_ID" &&
./.venv/Scripts/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In a second terminal at the same root, repeat the file-selection and loading
blocks linked above, then run:

**PowerShell**

```powershell
.\.venv\Scripts\python -m streamlit run ui\app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
```

**Git Bash**

```bash
./.venv/Scripts/python -m streamlit run ui/app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
```

For a local API set `API_URL=http://localhost:8000` in the chosen file **before
loading it**.
Open **http://127.0.0.1:8501**.

### Run only Streamlit against the deployed Azure API

Follow the README's [local Streamlit against Azure steps and shell commands](../README.md#test-local-streamlit-against-the-azure-api).
They sign in to the configured tenant, set `AZURE_HOSTED=false` for the local
UI, select the deployed HTTPS `API_URL`, check anonymous health, and start only
Streamlit on loopback. Do not start Uvicorn or a local API container for this
mode. The UI user's API app-role/delegated consent is required; the hosted API's
managed identity, not the UI user, performs Foundry inference.

If Streamlit reports **Configuration unavailable: Missing API_ENTRA_CLIENT_ID**
or **Missing AZURE_TENANT_ID**, its process did not receive the private identity
settings. Entering the Azure API URL in the sidebar is not enough. In a fresh
terminal at the repository root, explicitly select the existing private file
before starting Streamlit (replace `.env_test` if using another file):

**PowerShell**

```powershell
$env:ENV_FILE = (Resolve-Path -LiteralPath .env_test -ErrorAction Stop).Path
$env:AZURE_HOSTED = "false"
.\.venv\Scripts\python -m streamlit run ui\app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
```

**Git Bash on Windows**

```bash
export ENV_FILE=.env_test
export AZURE_HOSTED=false
./.venv/Scripts/python -m streamlit run ui/app.py --server.address 127.0.0.1 --server.maxUploadSize 50 --browser.gatherUsageStats false
```

This uses the existing Azure CLI sign-in and reads the explicitly selected file;
it does not deploy or start an API. Stop the old Streamlit instance before
restarting on the same port. Existing shell variables still take precedence over
the file, so use a fresh terminal when switching from a D365 test configuration.
Local token acquisition allows 60 seconds for the Azure CLI process instead of
the SDK's 10-second default: cold CLI startup was observed taking longer than
10 seconds on Windows. The API tenant and authentication checks are unchanged;
a timeout remains an explicit authentication failure, not a credential fallback.
If configuration loads but Azure CLI authentication fails, refresh sign-in to
that file's API token tenant using the README steps linked above. Do not change
the hosted API's issuer or app-role assignments to repair missing local settings.

While Streamlit is running, use **API configuration > API URL > Apply API URL**
in its sidebar to switch the origin without restarting. Only that browser
session changes, all four tabs use the new URL, and previous results are
cleared. The setting does not edit an environment file or change tenant,
API client ID or credential selection. For a different identity configuration,
restart with the appropriate environment settings.

Only configure a trusted API, since it receives the server identity's bearer
token and uploads. The URL must be an HTTPS origin without paths, query strings,
fragments or credentials; loopback HTTP remains available for local APIs.
Invalid entries show an error and do not replace the active URL; the last applied
API remains active while you correct the field, without discarding other inputs.

Use **Check API health** in the sidebar to send an anonymous `GET /health` to
the active API. The check has a 15-second timeout, does not acquire a token or
follow redirects, and requires HTTP 200 with JSON `status: healthy`.
Connection, timeout, HTTP and response-format failures are shown explicitly.
The result is cleared when you apply another API URL. A passing health check
does not validate API authorization or the Foundry dependencies.

Both schema-based tabs allow selecting a neutral schema, uploading a UTF-8 JSON
Schema, and editing its text. A new upload replaces the editor contents; removing
the upload restores the selected neutral schema. Manual edits remain intact
across unrelated UI actions. Press **Ctrl+Enter** after editing the schema to
apply the text before starting processing.
Rejected uploads disable only that tab's processing action, leaving other tabs
usable; removing the invalid upload restores the selected neutral schema.

All tabs show **Input document** on the left and **Output** on the right, with
independently scrollable panels. PDF previews use Streamlit's local PDF viewer
(`streamlit[pdf]` in the UI requirements), not an external document-viewing
service. Image previews are local too. For multi-upload workflows, the preview
selector displays one document at a time; processing still includes every
uploaded document. The output is the last completed request: rerun after
changing a document or schema.

**Structured OCR** sends its single document to `/extract`, which first obtains
OCR text and then passes that text and the schema to the configured Foundry
JSON-extraction model through project Responses. Claims Processing and
Document Extraction use the same two-stage extraction logic. This is an
instructed model call, not a separately registered agent resource. Native
`/ocr_json` and `/tools/ocr_json` remain single-call Mistral annotation endpoints;
the Structured OCR UI does not use them.

### HTTP 502 with a healthy API

A successful anonymous health check does not exercise OCR or Responses. Retry
**OCR Text** with a synthetic document, then compare it with **Claims Processing**,
**Document Extraction**, and **Structured OCR**. If OCR Text succeeds but the
two-stage workflows fail, investigate the text-model/Responses stage rather
than assuming ingress or OCR failed. Known, fixed API failure messages are displayed with guidance;
unknown upstream bodies remain hidden.

An older API image sent Responses input messages without their explicit
`type: message` discriminator. Foundry can reject those requests with HTTP 400,
which the API correctly surfaces as HTTP 502. The corrected API includes the
message type for both system and user input. Rebuild and intentionally update
the deployed API using [deployment step 5](azure-runbook.md#5-review-then-deploy-explicitly)
and `--update-existing-app` (also `--express` for an existing Express app).
Restarting only Streamlit does not change code already running in Azure.

Project deployment-membership checks, tenant/app-role validation and
`store=false` remain required; do not bypass them to make a smoke test pass.

### HTTP 403 from the hosted API

Streamlit shows the API's fixed, known authorization reason and guidance without
displaying arbitrary upstream response bodies. The checks happen before the
document is processed; an API authorization failure is not a request to add
Foundry permissions to the local UI user.

- **`QuoteIntake.Invoke app role required`**: the token does not carry the
  API's invocation role. An Entra administrator must open **Enterprise
  applications**, select the API application matching `API_ENTRA_CLIENT_ID`,
  then **Users and groups > Add user/group**, select the local Azure CLI user,
  choose **QuoteIntake.Invoke**, and assign it. This is an Entra application
  role, not an Azure subscription/resource IAM role. The identity that needs
  it is the user signed in to Azure CLI, not the browser user or the API's
  managed identity. Scripted administrators can instead use
  [Entra setup's explicit user/group assignment](azure-runbook.md#option-a-automate-the-app-registration)
  with that user's **directory object ID**.
- **`Delegated access_as_user scope required`** or
  **`App-only token identity required`**: have the administrator verify the
  exposed `access_as_user` scope, Azure CLI preauthorization/consent and v2
  token settings from [Entra setup](azure-runbook.md#2-register-the-api-in-microsoft-entra).
  Local human users need delegated tokens; do not work around the error by
  weakening API validation or introducing credentials.
- **HTTP 403 without a recognized API reason**: the cause is not yet established.
  Check Container Apps ingress/access restrictions and whether the request
  reached this API before changing role assignments.

After an assignment, allow for Entra propagation and refresh Azure CLI sign-in
in the intended tenant. A token issued before the role was assigned can retain
the old claims until refreshed. If necessary, sign out the affected CLI account
and sign back in. Restart local Streamlit with `AZURE_HOSTED=false` and retry
only a small synthetic document. Keep `API_URL` and `API_ENTRA_CLIENT_ID` aligned
with the same deployed API. Subscription Contributor and extra Foundry roles
do not fix a missing `QuoteIntake.Invoke` claim.

## Option B: Podman or Docker Desktop (Linux containers)

The same Dockerfiles, OCI images and Python wrapper support both engines.
**No Compose plugin and no host Azure CLI token-directory mount are needed.**

1. Start Docker Desktop in Linux-container mode, or install Podman and initialize
   and start its Linux machine using Podman's supported setup instructions.
   Check **one** engine:

   **PowerShell**

   ```powershell
   docker info
   # OR
   podman info
   ```

   **Git Bash**

   ```bash
   docker info
   # OR
   podman info
   ```

2. Install only the local wrapper dependency, if you have not installed the full
   development requirements:

   **PowerShell**

   ```powershell
   python -m pip install python-dotenv==1.2.1
   ```

   **Git Bash**

   ```bash
   python -m pip install python-dotenv==1.2.1
   ```

3. Run the following with `docker`, or replace **every** `--engine docker`
   with `--engine podman`. Load the chosen file in this terminal first as
   described above; `login` and `up` use its path:

   **PowerShell**

   ```powershell
   python -m scripts.containers --engine docker build
   python -m scripts.containers --engine docker smoke
   python -m scripts.containers --engine docker --env-file "$env:ENV_FILE" login
   python -m scripts.containers --engine docker --env-file "$env:ENV_FILE" up
   ```

   **Git Bash**

   ```bash
   python -m scripts.containers --engine docker build
   python -m scripts.containers --engine docker smoke
   python -m scripts.containers --engine docker --env-file "$ENV_FILE" login
   python -m scripts.containers --engine docker --env-file "$ENV_FILE" up
   ```

   `smoke` needs no environment file or Azure sign-in. It checks API/UI
   readiness, rendering all four tester tabs, anonymous API rejection and the local Azure CLI installation,
   then removes only its own temporary containers. It does **not** test model
   inference or create live Azure resources.

4. During `login`, complete the Azure CLI device-code instructions yourself.
   A conditional-access policy may prohibit device flow; stop and obtain an
   approved sign-in approach rather than bypassing the policy.
   Tokens stay in a dedicated local named volume, isolated by environment-file
   path. They are never put in an image, Git, an environment file or a log.
   The volume persists across `down`; protect it like a local credential cache.
5. `up` binds **only host loopback** on 8000 and 8501. The UI shares the API
   container's network namespace and calls `localhost:8000`; neither host
   networking nor special `host.docker.internal` DNS is required.
   Podman uses ownership mapping only on its dedicated named cache volume.
6. Open **http://127.0.0.1:8501**. Test all four tabs with a small synthetic
   PDF/PNG/JPEG and the motor-fleet schema. Inspect extracted values, not just
   HTTP status. Missing permissions must fail, never silently use a key.
7. Stop only this environment's containers:

   **PowerShell**

   ```powershell
   python -m scripts.containers --engine docker --env-file "$env:ENV_FILE" down
   ```

   **Git Bash**

   ```bash
   python -m scripts.containers --engine docker --env-file "$ENV_FILE" down
   ```

   The wrapper refuses to delete containers/volumes belonging to another
   project. It never prunes images, other workloads or auth volumes.
   To discard sign-in state later, stop the containers, identify the exact
   volume printed at `login`, and remove only that dedicated volume through
   the chosen engine after confirming it is no longer needed.

### Package mirrors and corporate networks

Builds use verified HTTPS to PyPI by default. If your network requires an
approved mirror, supply its noncredential HTTPS URL:

**PowerShell**

```powershell
python -m scripts.containers --engine docker --index-url "https://<approved-package-host>/simple/" build
```

**Git Bash**

```bash
python -m scripts.containers --engine docker --index-url "https://<approved-package-host>/simple/" build
```

No URL credentials/query tokens, `--trusted-host`, disabled TLS verification,
or corporate configuration belongs in source. Configure any approved proxy/CA
through your organization's supported container-engine process. Do not weaken
TLS to make a build succeed.

### Production versus local image

`--target local` includes Azure CLI in a separate Python environment for
interactive development. The default **production** target excludes it and
uses managed identity when hosted on Azure:

**PowerShell**

```powershell
docker build --target production -f api\Dockerfile -t quote-intake-api:production .
# Same command with podman instead of docker.
```

**Git Bash**

```bash
docker build --target production -f api/Dockerfile -t quote-intake-api:production .
# Same command with podman instead of docker.
```

The deployer uses that production target by default. Do not expect a
production image on a laptop to have an Azure managed identity.

## Authentication and expected API contracts

Streamlit calls as the **server's signed-in CLI/managed identity**, not each
browser user. Do not expose this development UI publicly. Any hosted UI requires
an independently secured access layer and deliberate identity design.

| Endpoint | Request | Successful response |
|---|---|---|
| `/health` | GET, anonymous | `status: healthy` |
| `/tools/ocr` | JSON `document_base64`, `filename` | `status`, `text`, `character_count`, `pages_processed`, `error`, provider `confidence` |
| `/tools/classify` | JSON `email_text` (nonblank, 1..65536 characters) | `success`, `data`, `error`, `confidence`, `ocr_confidence: null`; `data` conforms to `schemas/email-classification.json` |
| `/tools/ocr_json` | JSON `document_base64`, `filename`, object `schema` | `success`, `data`, `error`, `confidence`, `ocr_confidence` |
| `/ocr_json` | Multipart `file` and `schema` or `schema_file` | same envelope |
| `/extract` | Multipart `files` and JSON-string `schema` | same envelope |
| `/process-claim/multi-upload` | Multipart `files` | same envelope |
| `/process-claim/upload` | Multipart `file` | same envelope |
| `/process-claim/base64` | JSON `image_base64`, `filename` | same envelope |

`/base64` and `/multi-upload` are aliases. All business endpoints require bearer
authentication and authorization. Malformed input, invalid credentials and
upstream errors use non-2xx responses with a sanitized failure envelope.

Files: 1..20 for multi-upload, at most 50 MiB each, PDF/JPEG/PNG with matching
signature. Schema: inline Draft 7 object, at most 65536 bytes/depth 16, no
references. Final model JSON is validated against the schema.

### Confidence metadata and output-panel metrics

Structured extraction returns an unchanged schema-conforming `data` object,
plus `confidence` and `ocr_confidence` metadata. Classification returns model
confidence without OCR metadata. For example:

```json
{
  "success": true,
  "data": {"policy_number": "DEMO-001"},
  "error": null,
  "confidence": {
    "score": 0.87,
    "source": "model_self_reported",
    "calibrated": false
  },
  "ocr_confidence": {
    "score": 0.98,
    "minimum_score": 0.66,
    "source": "ocr_provider",
    "aggregation": "mean_page_confidence",
    "calibrated": false,
    "page_count": 2,
    "scored_page_count": 2
  }
}
```

The JSON extractor supplies its confidence in the same model call as the data;
the API rejects missing, nonnumeric, nonfinite or out-of-range model scores.
This is **uncalibrated model self-assessment**, not a measured probability that
the extraction is correct. Native annotation endpoints request the same
data/confidence separation without adding another model call.

OCR requests ask the provider for page confidence. `score` is the mean of page
averages, weighted by page count across documents, rounded to six decimals.
`minimum_score` is the lowest provider-reported token minimum across those
pages. These recognition scores do not measure semantic extraction accuracy.
If any page lacks scores, the overall score is `null`, with actual scored/total
counts retained; invalid reported scores fail instead of being silently clamped.
OCR Text exposes this metadata as its `confidence` field.

Every Streamlit output panel shows **AI extraction confidence** and/or **OCR
recognition confidence** as appropriate. Missing metadata from an older API or
incomplete provider scores displays **N/A** with an explanation. The existing
Download JSON action still exports the schema data for structured results;
confidence metadata is available in the API response and the panel metrics.

The motor-fleet schema's item/overall confidence values are still deterministic
field-completeness scores. They are separate from model self-assessment and
provider recognition confidence. None of these scores constitutes underwriting
approval or substitutes for validation and human review.
