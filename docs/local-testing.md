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
loading it**. To test the hosted API, use its HTTPS URL instead and do not start
a local API.
Open **http://127.0.0.1:8501**.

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
| `/tools/ocr` | JSON `document_base64`, `filename` | `status`, `text`, `character_count`, `pages_processed`, `error` |
| `/tools/ocr_json` | JSON `document_base64`, `filename`, object `schema` | `success`, `data`, `error` |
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

The motor-fleet schema's confidence values are deterministic field-completeness
scores, **not calibrated probabilities or underwriting approval**.
