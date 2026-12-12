# Validation boundary

## Foundry project and observability changes

The API now requires a Foundry project, checks model membership before document
inference, uses project-scoped Responses for classification and extraction, and exports content-free
hosted request/dependency telemetry to Application Insights with managed
identity. Deployment can create or reuse the project, workspace and monitoring
resource; shared resources are not silently reconfigured.

Offline tests cover project creation/reuse and incompatible accounts,
cross-account/project endpoint rejection, blocked/connected model membership,
Responses failures, monitoring reuse/authentication settings, and telemetry
privacy. They do **not** certify live project registry visibility, regional OCR
support, Foundry/Azure Monitor RBAC propagation, or actual telemetry ingestion.
The original delivery results below are historical, not acceptance of these
new cloud integrations.

Classification now enters through protected `/tools/classify` with `{email_text}`.
Offline tests cover authentication before parsing, bounded/nonblank input,
rejection of caller-selected models/endpoints, registry-before-inference ordering,
the configured project Responses URL/token, `store=false`, strict classification
output validation and fail-closed refusals. Flow tests verify the API connection,
request body, envelope parsing and removal of direct classifier calls.
Native Mistral OCR still uses the Azure Foundry parent account's provider route
after project validation; project-only OCR routing is not claimed.

## Initial delivery checks

- **158 tests passed**, with **16 subtests**, against a fresh environment
  restored from the pinned requirements, with Python warnings treated as errors.
  This includes the optional external-archive reproduction/privacy test.
- `pip check` reported no broken requirements; Python compilation passed.
- Docker Desktop built both local images. The smoke command verified API/UI
  readiness, all four rendered Streamlit tabs, anonymous API rejection and
  Azure CLI availability, and removed its temporary containers.
- The production API image built and imported successfully with Azure CLI
  excluded. No Azure credentials were used for container validation.
- The unmanaged candidate was rebuilt deterministically from the sanitized
  source. Original branding, private defaults and credential values were
  checked locally without including those values in this repository.
- Podman was not installed on the validation host. Its command variants are
  covered by offline tests; a real Podman runtime test remains outstanding.
- No live Azure deployment, Dataverse import, model inference, sign-in or
  email transmission was performed.

## What can be established locally

- Offline tests cover tenant-specific signed JWT verification, role/scope
  enforcement, protected endpoints, malformed/oversized inputs, final schema
  validation, confidence calculation, bearer-only UI calls, resource-selection
  helpers, both engine command variants and owned-container cleanup.
- The source export can be reproduced locally, with original private values
  absent. Packing is deterministic, and archive members match source bytes.
- Container smoke tests exercise API/Streamlit startup, anonymous API rejection
  and Azure CLI availability without sign-in or model calls.

## What needs receiving-environment acceptance

- Model availability, marketplace terms, quota, Azure RBAC propagation,
  tenant consent and actual Entra token claims.
- Azure resource creation/update and authenticated OCR/model inference.
- Dataverse solution import/dependencies, connection mapping, app publishing,
  BPF activation and least-privilege app access.
- Power Automate classification/OCR action transport, record mapping,
  deduplication, manual-review and independently authorized approval/send.
- Podman execution on the intended host if only Docker Desktop is available
  for local validation.

Do not treat passing offline tests or `/health` as any of those acceptance
results. Keep packaged flows guarded/off until the Power Platform runbook's
checks pass. No real email or customer document is an acceptable smoke-test
fixture.
