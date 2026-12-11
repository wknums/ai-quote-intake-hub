# AI Quote Intake Hub

A neutral, passwordless Azure deployment of an Azure AI Foundry based document classification and OCR to Json API with a local Streamlit UI based tester
derived from challenges 4 and 5 in https://github.com/microsoft/claims-processing-hack , plus rebuildable Dynamics 365/Dataverse solution
source for email classification and insurance schedule extraction.

## Follow these guides in order

1. [Azure and Microsoft Entra setup](docs/azure-runbook.md):
   prepare a private `.env_dev` (or `.env_test`, `.env_prod`), reuse named
   resources, and create missing resources. Optional scripts can
   [automate Entra setup](docs/azure-runbook.md#option-a-automate-the-app-registration)
   and [assign managed-identity/local-user permissions](docs/azure-runbook.md#optional-assign-runtime-and-local-installer-permissions).
   Their `--apply` runs save resulting IDs into the chosen environment file.
2. [Local API and Streamlit testing](docs/local-testing.md):
   run Python directly, or use **Podman or Docker Desktop** with the same images
   and commands. No Compose dependency.
3. [D365 / Power Apps / Power Automate runbook](docs/power-platform-runbook.md):
   import the sanitized candidate, configure signed-in connections, validate
   email classification/OCR, publish the model-driven app, and enable only
   the flows you have tested.
4. [Export assessment](docs/solution-export-assessment.md):
   what the original export actually contains, what changed, and what still
   requires target-environment verification.

See [validation results and limits](docs/validation.md) before activation.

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

API hosting defaults to standard Container Apps. The optional
[`--express` deployment mode](docs/azure-runbook.md#optional-container-apps-express-preview)
uses Container Apps Express with the same API image, managed identity, Foundry
governance and Application Insights. Its CLI extension prerequisite is documented
once in the Azure runbook.

## Included

| Location | Purpose |
|---|---|
| `api/` | FastAPI OCR, structured extraction, mandatory Foundry project checks and content-free telemetry |
| `ui/` | Streamlit tester: claims, multi-document extraction, structured OCR and OCR text |
| `schemas/` | Neutral JSON Schemas; no customer documents |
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
    flows -->|"Entra ID connection<br/>JSON/base64 OCR request"| api
    flows -->|"Separate Entra ID connection"| classifier

    subgraph azure ["Azure API hosting and observability"]
        api["FastAPI on Azure Container Apps<br/>Standard or Express; managed identity"]
        api -.->|"Content-free request/dependency telemetry"| insights["Application Insights"]
        insights --> logs["Log Analytics workspace"]
    end

    subgraph foundry ["Microsoft Foundry parent account"]
        classifier["Azure OpenAI deployment<br/>Email classification"]
        ocr["Mistral OCR deployment<br/>OCR text or structured JSON"]
        subgraph project ["Foundry project"]
            registry["Deployment registry"]
            responses["Responses API<br/>Schema-based extraction"]
        end
    end

    api -.->|"Check membership before every model call"| registry
    api -->|"OCR provider endpoint"| ocr
    api -->|"OCR text + JSON Schema"| responses
```

API results return to the calling flow or tester; flows persist the extracted
records in Dataverse. All API model calls require the project registry check.
The separate classifier targets an approved deployment in the same parent account
but does not inherit that check. Packaged flows remain **OFF and guarded** until
the [Power Platform runbook](docs/power-platform-runbook.md) is completed.

### Authentication, not keys

- Every business endpoint requires a tenant-specific Microsoft Entra v2 token
  and the `QuoteIntake.Invoke` app role. Delegated tokens also need
  `access_as_user`. `/health` and its `/` alias are anonymous; API documentation
  routes are disabled.
- Local Python uses Azure CLI sign-in. Local containers have an isolated Azure
  CLI sign-in volume. Azure-hosted API uses managed identity and Azure RBAC.
- Every model operation checks the configured Foundry project's deployment
  registry before sending document content. Text extraction uses its Responses
  endpoint; Mistral OCR uses the same parent Foundry resource's provider endpoint.
- Hosted request/dependency telemetry goes to workspace-based Application
  Insights using managed identity. Local authentication is disabled on new
  Application Insights resources; no telemetry credential belongs in an env file.
- Power Automate uses separate signed-in **HTTP with Microsoft Entra ID**
  connections for the custom API and classifier. Premium licensing, consent,
  Dataverse roles and Azure inference RBAC are required.
- No API-key fallback, client-secret credential, anonymous extraction option,
  storage key or committed environment-specific configuration.

## Important limits

The Dynamics 365 / Power Apps / Power Automate solution export (the package containing tables, the model-driven app, and automated flows) is **not safe to use as-is**. contains a model-driven app, not a canvas app. All packaged flows remain **OFF and guarded**
until the receiving administrator finishes the runbook. Source is rebuildable;
successful XML/JSON tests do not certify a Dataverse import.

OCR now includes `/tools/ocr_json`, a JSON/base64 adapter for Power Automate's
text-only HTTP connector. It shares native processing with multipart `/ocr_json`.
Both return `{success, data, error}`. The flow source is wired to that adapter.

Extraction preserves the OCR-then-schema workflow using Entra-authenticated
Foundry REST calls. Deployment creates or reuses a project under an
`AIServices` Foundry account with project management enabled. Both models must
be deployments of that parent account and visible through the project; external
connection-backed deployments are rejected. No per-request agent lifecycle or
blob-upload bridge is used, and extraction Responses set `store=false`.

Projects are not exclusive model/quotas boundaries: their parent account hosts
the deployments. Use a dedicated Foundry account when account-level isolation
is required. The separate Power Automate classifier must also target an approved
deployment in that Foundry account.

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
