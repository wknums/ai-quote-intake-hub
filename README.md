# AI Quote Intake Hub

A neutral, passwordless deployment of the document API and Streamlit tester
derived from challenges 4 and 5, plus rebuildable Dynamics 365/Dataverse solution
source for email classification and schedule extraction.

## Follow these guides in order

1. [Azure and Microsoft Entra setup](docs/azure-runbook.md):
   prepare a private `.env_dev` (or `.env_test`, `.env_prod`), reuse named
   resources, and create missing resources.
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

## Included

| Location | Purpose |
|---|---|
| `api/` | FastAPI OCR, native structured OCR, schema extraction and claims endpoints |
| `ui/` | Streamlit tester: claims, multi-document extraction, structured OCR and OCR text |
| `schemas/` | Neutral JSON Schemas; no customer documents |
| `power-platform/source/` | Unmanaged solution XML/XAML/flow JSON: app, tables, forms, views and BPF |
| `power-platform/scripts/` | Deterministic source-to-ZIP packer and local archive sanitizer |
| `scripts/` | Opt-in Azure deployment and Podman/Docker lifecycle tools |
| `tests/` | Offline authentication, API, UI, packaging and deployment-command tests |

```text
Incoming email -> Dataverse Email -> classification flow -> Azure OpenAI
                                     |
                                     +-> authenticated JSON OCR API -> Mistral OCR
                                     |
                                     +-> Quote Intake / Schedule Items -> reviewer
Streamlit tester -----------------------> authenticated API
```

### Authentication, not keys

- Every business endpoint requires a tenant-specific Microsoft Entra v2 token
  and the `QuoteIntake.Invoke` app role. Delegated tokens also need
  `access_as_user`. `/health` and its `/` alias are anonymous; API documentation
  routes are disabled.
- Local Python uses Azure CLI sign-in. Local containers have an isolated Azure
  CLI sign-in volume. Azure-hosted API uses managed identity and Azure RBAC.
- Power Automate uses separate signed-in **HTTP with Microsoft Entra ID**
  connections for the custom API and classifier. Premium licensing, consent,
  Dataverse roles and Azure inference RBAC are required.
- No API-key fallback, client-secret credential, anonymous extraction option,
  storage key or committed environment-specific configuration.

## Important limits

The export is **not safe to use as-is**. Its sanitized replacement contains a
model-driven app, not a canvas app. All packaged flows remain **OFF and guarded**
until the receiving administrator finishes the runbook. Source is rebuildable;
successful XML/JSON tests do not certify a Dataverse import.

OCR now includes `/tools/ocr_json`, a JSON/base64 adapter for Power Automate's
text-only HTTP connector. It shares native processing with multipart `/ocr_json`.
Both return `{success, data, error}`. The flow source is wired to that adapter.

Extraction preserves the OCR-then-schema workflow using Entra-authenticated
REST calls instead of creating preview Foundry agent versions per request.
No Foundry project/agent lifecycle or blob-upload bridge is required. Both model
deployments must be in the configured AI account.

The included quote/send flows are demonstration source, not a production
underwriting or approval system. Production approval, deduplication and send
authorization must be completed as described in the runbook. Never enable the
send flow merely because an import succeeded.

## Verify and rebuild

With Python 3.11+:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python power-platform\scripts\package_solution.py pack --output power-platform\build\AIQuoteIntakeHub_unmanaged.zip
```

The original repository, history, environment files, raw export, customer
documents, screenshots and Terraform state are intentionally excluded.
Preserve the [MIT license](LICENSE) when redistributing.
