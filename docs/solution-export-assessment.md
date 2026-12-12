# Solution export assessment

## Evidence and scope (recorded before implementation)

The local unmanaged export was inspected in memory, together with the two
Markdown quote/email/schedule runbooks and their RTF companions. No original
runbook, screenshot, environment file, or raw archive is redistributed.
The runbooks describe the intended demonstration, not proof of deployed behavior.

The archive has **21 entries**:

| Component | Actual export evidence |
|---|---|
| Tables | 3: quote intake, schedule item, and BPF instance |
| Attributes | 92 total including platform/system attributes (41 / 29 / 22) |
| Forms | 8 (4 quote intake, 3 schedule item, 1 BPF instance) |
| Saved queries/views | 26 (9 / 7 / 10 respectively) |
| Relationships | 19 |
| Cloud flows | 3 JSON definitions: intake/classify/extract, indicative quote, send approved quote |
| BPF | 1 workflow plus XAML, four stages: Intake, Review, Quote, Sent |
| Formula source | 1 XAML |
| Model-driven app | **Present**: one AppModule and one sitemap, linking both business tables |
| Canvas app | **Absent**: no canvas component or canvas payload |
| Security roles | No role definitions; app role mappings are source-environment references, not portable roles |
| Connections | 3 logical references (two Dataverse, one Content Conversion); no portable sign-in sessions |
| Environment variables | 13 exported definitions |

The app's presence does not establish that it is published, shared, or usable in
another environment. Its main forms, grids, icon, and app settings depend on
platform components. MissingDependencies lists AppModule Web Resources 2.5,
Base Custom Controls 9.0.2609.4004, and PowerAppsAppFramework 1.0.0.27.
These dependencies must be resolved by the target platform, not fabricated here.

## Confirmed gaps and unsafe assumptions

- The export includes credential-related configuration and environment-specific
  defaults. Treat the original credentials as compromised: the owning
  administrator must revoke/rotate them and investigate use. Values are not
  reproduced here.
- Original cloud flows are activated in workflow metadata. All delivered cloud
  flows and the BPF will be draft/off. Cloud flows additionally receive a
  terminating rebuild guard so accidentally enabling them cannot send mail.
- Intake uses a Dataverse incoming-email trigger, not an Outlook trigger.
  Its exported recipient condition is a broad string check, not an adequate
  queue-bound production filter.
- Classification calls an Azure OpenAI Responses-style endpoint. The original
  response parser has no strict category/range contract and needs validation.
- The structured extraction branch consumes only the **first** filtered schedule
  attachment, calls multipart structured OCR, and parses `success/data/error`.
  There is no separate OCR-text action or multi-document extraction action.
- There is no Power Automate Approvals connector action. Approval is a mutable
  intake-stage value. A BPF stage is guidance, **not an authorization boundary**.
- The send flow creates a Dataverse email, resolves a queue by display name,
  invokes SendEmail, and updates the stage. There is no exactly-once send
  guarantee, deduplication key, or transactional outbox.
- Model confidence values are not measured OCR accuracy. Exported decimals have
  inconsistent ranges/precision; rebuild must use 0..1 consistently.

## Delivered transformation

The transformation retains component identities, XML namespace declarations,
forms, relationships, formula and BPF source; rename customer-derived identifiers
coherently to the neutral `qih` publisher; remove source role mappings,
credentials and connection-instance metadata; and clears deployment defaults.
Only structured documents and their identifier tokens are transformed, never
arbitrary GUID substrings.

## Authentication decision

Microsoft's connector reference, checked through Microsoft documentation tools,
documents `shared_webcontents` **InvokeHttp** with `method`, `url`, `headers`,
and **string** `body`; the response body is documented as string.
It also explicitly excludes binary uploads/multipart binary content.
The backend therefore adds a JSON/base64 structured OCR adapter instead of
sending binary multipart through this connector. The delivered flows remain
OFF and guarded until tenant connections, business gates and import validation
have completed.

The classifier action uses signed-in-user InvokeHttp to the protected API's
`/tools/classify` with `{email_text}`, a strict category/range schema and the
`success,data,error` envelope. The API performs project-governed Foundry Responses
inference; no flow calls a model endpoint directly. Structured OCR uses the
implemented `/tools/ocr_json` adapter, preserving the original data envelope.
Exact contracts are in `power-platform/blueprints/http-actions.json`.
The motor-fleet schema is aligned with the API's deterministic completeness
extension; model-supplied scores are replaced before final validation.
No client credential OAuth, API-key action, or credential variable is retained.
Connection resource URLs, deployment names, queue/mailbox settings and sign-ins
must be supplied by the receiving administrator.

References:

- https://learn.microsoft.com/en-us/connectors/webcontents/
- https://learn.microsoft.com/en-us/power-apps/developer/data-platform/import-export-solutions
- https://learn.microsoft.com/en-us/power-apps/maker/model-driven-apps/build-first-model-driven-app

## Verification boundary

Local validation can establish JSON/XML well-formedness, reference closure,
fail-closed flow state, sanitization, and deterministic archive/source equivalence.
It cannot establish Dataverse import acceptance, connector consent, token claims,
app publishing, BPF activation, attachment transport, or email delivery.
No live import, tenant deployment, or email transmission is performed.
