# Validation boundary

## D365/API synchronization checks

- Full suite: **339 tests and 90 subtests passed** with warnings treated as
  errors, including original-archive reproduction and the protected mock quote
  API. Earlier grouped counts are historical, not additive.
- Same-tenant defaults and a separate D365 token issuer are covered, including
  rejecting the hosting issuer on a D365-configured API, preserving scope/role
  IDs, deployment of both tenant settings, and runtime-only permission grants.
- Connector success-envelope schemas accept actual API response shapes, reject
  invalid success/data/confidence, and keep model confidence, provider OCR
  confidence and schedule completeness distinct. Regeneration is idempotent;
  guarded/off workflow state and secure action inputs/outputs are preserved.
- The candidate was rebuilt from sanitized source and **successfully imported**
  into a separate sandbox. Import exposed two serializer defects: added XML
  declarations and blank numeric publisher address fields. Serialization now
  preserves original declaration presence and omits optional publisher addresses.
  Live readback verified all three tables, all four packaged workflows draft/OFF,
  the three cloud-flow rebuild guards, the mapped API connection and the imported
  model-driven app. The app was initially verified as unpublished; it was later
  explicitly published in the sandbox for the nonadmin acceptance test.
  Published-app inventory alone is not a valid proxy for the first import.
- A separate D365 test API was deployed against existing hosting resources,
  leaving the existing Streamlit API and its private configuration unchanged.
  The new API's health passed and it rejected the existing Streamlit token.
  D365-issued authenticated classification, OCR text and native structured JSON
  passed, including expected synthetic fleet fields, schema validation and
  model/provider confidence metadata. The final image-only update preserved the
  API's existing configuration/identity and the original API deployment.
- The protected mock quote endpoint `/tools/quote` was added and deployed.
  Offline/live validation verified strict ZAR input, deterministic 3.5% pricing,
  decimal rounding, HTML escaping, text/JSON transport and the generated draft.
  A synthetic total of 100000 returned an indicative premium of 3500.
- CSR-selectable OCR templates and Resubmit OCR were added. The live form,
  metadata and QIH-2 flow were read back in insurance-2. A low-confidence intake
  was switched to Personal Lines and Resubmit OCR; the original linked Email
  attachment was rerun, the prior Schedule Item was replaced, the target key
  and `document_type` became `personal-lines-schedule` /
  `personal_lines_schedule`, and the still-incomplete result correctly returned
  to Needs Review with the selected template in the reason.
- Playwright checks exercised the existing Streamlit API through OCR Text and
  two-stage Structured OCR using a synthetic one-page fleet PDF. OCR preserved
  its text; schema-based extraction returned the synthetic insured, one item and
  the expected sum insured/total, with both confidence displays. Playwright was
  later run against the live model-driven Quote Intake form from a fresh
  browser profile after the form was published. Draft Response, Extracted JSON
  and Extracted Markdown were all mounted and visible; the JSON control was
  populated with multiline, parseable indented JSON. A fresh profile is required
  to avoid the stale form metadata cached by an already-open Dynamics session.
- A new sandbox and secretless D365-directory resource registration were
  provisioned. The registration's v2 token setting, delegated scope, Invoke
  role, optional identity claim and CLI preauthorization were read back.
  Interactive D365 sign-in, the approved user Invoke-role assignment and
  user-scoped connector consent were completed. The preauthorized connector
  rejected the custom API; the non-preauthorized `shared_webcontentsv2`
  connection is connected and exercised successfully.
- Real flow validation corrected the connector's serialized `request/*`
  parameters, supported per-action secure-data flags and unused blank
  environment-variable bindings. Live execution also showed that JSON responses
  lost null-valued properties in the connector. All four tool actions now request
  `Accept: text/plain`: identical validated JSON/OCR/confidence output travels as
  text and is parsed strictly, preserving nested nulls. Default JSON responses
  and Streamlit routes are unchanged; required schemas were not relaxed.
- **The final manual NO SEND Power Automate run succeeded**: classification,
  native structured OCR, strict envelope/data parsing and synthetic-value checks,
  followed by exactly one Needs Review intake and one linked schedule item.
  Dataverse readback verified the synthetic insured, one vehicle, registration,
  ZAR currency, sum insured/total 100000, nested nulls, classification confidence
  and matching extraction/item completeness scores.
  Earlier failed attempts created no records. No email trigger/send action was
  present. The separate manual test flow is now OFF; packaged workflows remain
  OFF and guarded. Secure settings were restored before the successful run.
- One approved no-write diagnostic exposed only synthetic HTTP response output;
  request inputs/authentication remained secured. Packaged privacy settings were
  not weakened. Do not copy real data, tokens, headers or run output into source.
- The original local Streamlit configuration was preserved. A later live check
  reproduced the SDK's 10-second Azure CLI process timeout; the same credential
  succeeded with a 60-second bound. Local credentials now use that bound, without
  changing tenant selection or hosted managed identity. Authenticated OCR text
  and provider confidence through the original UI client/API passed afterwards.
- **Full shared-mailbox acceptance passed.** The pre-existing shared `quotes@`
  mailbox was repurposed into the insurance-2 queue only after its synchronization
  methods were set to None in the original organization. Both inbound and
  outbound mailbox configuration tests reported Success in insurance-2. Two
  approved synthetic emails with one PDF each were synchronized:
  - the clean request produced `QUOTE_REQUEST`, extraction confidence above the
    threshold, one schedule item, total 100000 and mock premium 3500, then
    reached Quote Ready for Approval;
  - the incomplete request produced a Needs Review record with extraction
    confidence 0.30 and a specific missing-field reason.
- **CSR correction/resubmission passed.** Signed in as nonadmin Alex Baker,
  the CSR edited the low-confidence Schedule Item registration and sum insured,
  saved it in the model-driven app, and set Data Verified. QIH-2 resubmitted the
  current D365 child data to `/tools/quote`; 50000 total returned premium 1750
  and the record reached Quote Ready for Approval.
- The main Quote Intake form now exposes editable Extracted JSON, Extracted
  Markdown, Draft Response and the editable Schedule Item grid. This is the
  same human-review path as the original runbook; corrected rows are included in
  the quote request.
- `Extracted JSON` is displayed as indented JSON from the existing
  `/tools/ocr_json` response. The route still returns the same validated `data`
  object; a separate `formatted_data` display copy is returned only by that OCR
  JSON adapter. No new endpoint or formatting API was introduced. Existing
  Dataverse records were backfilled with equivalent indentation, and the CSR
  form now uses independent sections for Draft Response, Extracted JSON and
  Markdown so the tall rich-text control cannot overlap or suppress the JSON
  control.
- **Full D365 outbound acceptance passed.** After explicit approval, one clean
  quote was changed to Approved - Send. QIH-3 resolved the queue by the configured
  shared mailbox address, created and sent one outgoing Dataverse Email, linked
  it to the intake and set Quote Sent/Quote Sent On/turnaround. The synthetic
  requester received the quote from the shared mailbox; the received draft
  contained total ZAR 100000, premium ZAR 3500, item MAIL-001 and the mock-rating
  disclaimer. No other outbound quote was sent.
- The live insurance-2 flows QIH-1, QIH-2 and QIH-3 are active and unguarded;
  the shared mailbox is enabled and processing. The packaged source and rebuilt
  ZIP remain fail-closed/OFF until a receiving administrator completes the
  same explicit gates. The separate historical no-send test remains OFF.
- **Nonadmin D365 UI acceptance passed.** Alex Baker, signed in through an
  existing D365-tenant browser session, received Basic User plus a dedicated
  Quote Intake role rather than administrator access. The role grants only
  Create/Read/Write/Append/Append To on the two user-owned business tables at
  the minimum depth needed to see the flow-created record, plus required Read on
  the organization-owned BPF table. The app is associated with that role and
  published. Alex could open the app, see the email-created intake on the active
  view, open the Needs Review form, inspect category/stage/confidence/insured/
  total and see the related TEST-001 child with 100000 amount and 1.00 confidence.
  Enrico's originally selected test role remains assigned but no additional
  login was performed as Enrico.
- Deduplication replay, repeated-send idempotency, nonemail trigger edge cases,
  independent approver authorization, production rate integration and production
  email policy remain unverified. The test send was explicitly approved. The
  original environment remains, but its synchronization for the reused shared
  mailbox is intentionally set to None.
- Changed/nonignored working candidates and all 16 rebuilt ZIP members were
  scanned locally for private environment values and high-signal credential
  patterns, with no findings beyond generic examples already present in the
  baseline and reused in local configuration. Private environment files remain
  ignored and absent from the index. This is not an outgoing-history/push audit;
  no commit or push was requested or performed.

These are bounded observations, not production certification or evidence for
deduplication replay and independent approval controls.
Environment identifiers, private configuration, run logs and browser captures
are deliberately excluded from this record.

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
- Azure resource creation/update and authenticated OCR/model inference outside
  the specific deployments and synthetic cases recorded above.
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
