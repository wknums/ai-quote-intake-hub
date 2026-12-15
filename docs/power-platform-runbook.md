# AI Quote Intake Hub: fresh-environment runbook

**Audience:** a beginner maker working with a Dynamics 365/Dataverse administrator.
**Safety:** do this in a disposable sandbox with synthetic documents and a test
mailbox. Creating this repository did not deploy resources or send email.
Azure deployment is a separate explicit opt-in command.
The source includes a real model-driven app, not a canvas app. Its presence does
not prove target import/publish success. Read
[the assessment](solution-export-assessment.md) before starting.

## 1. Prepare people, licenses and environment

1. Ask an administrator to provision a sandbox with Dataverse, a database,
   English (1033) support, and the required Dynamics 365 email features.
   Record the target platform version privately. Back up any existing environment.
2. Obtain suitable Power Apps Premium or qualifying Dynamics 365 app-use rights
   for users, and appropriate Power Automate Premium/process licensing for
   Dataverse, Content Conversion and **HTTP with Microsoft Entra ID**. Premium
   HTTP was approved for this design; it is not included in every Microsoft 365
   entitlement. Have the licensing administrator validate the actual scenario.
3. Use System Administrator/System Customizer and Environment Maker privileges
   only for initial setup. Have an Entra administrator available for delegated
   consent, an Azure role-assignment administrator for the API's Foundry access, and an
   Exchange/Dynamics administrator for the test queue/mailbox.
4. Confirm DLP policies permit Dataverse, Content Conversion and
   `shared_webcontentsv2` in the same business-data group. Confirm regional/cloud
   availability, network reachability, retention, and document-data residency.
5. Have the backend owner deploy and protect the API separately. All tool/upload
   routes require authentication; `/health` and its `/` alias are anonymous. Health success
   does not verify permissions or extraction. No API key, client secret, token,
   password, tenant URL, or mailbox address belongs in this repository.
6. Ask the owner of the source environment to revoke/rotate its exported
   credentials and investigate their use. Do not copy any of those settings.

## 2. Generate, inspect and import a candidate

1. Install/use Python 3.11+ locally; no extra packages or generic tooling needed.
   From the repository root run the block for your shell. These offline commands
   do not require an Azure environment file or sign-in. For separate Azure/API
   work, first [select and load the chosen file](azure-runbook.md#3-create-one-private-configuration-file-per-environment)
   in that terminal. Shell settings do not populate Dataverse's **Current
   values**; set those explicitly in section 4.

   **PowerShell**

   ```powershell
   python -m unittest discover -s tests -p test_power_platform.py -v
   python power-platform\scripts\package_solution.py pack --output power-platform\build\AIQuoteIntakeHub_unmanaged.zip
   ```

   **Git Bash on Windows**

   ```bash
   python -m unittest discover -s tests -p test_power_platform.py -v
   python power-platform/scripts/package_solution.py pack --output power-platform/build/AIQuoteIntakeHub_unmanaged.zip
   ```

2. This ZIP is a **candidate unmanaged import**, not certified by local tests.
   Source is classic solution XML, so do not feed it to `pac solution pack` as
   though it were a PAC folder. The supplied packer uses the correct archive root.
   Preserve the source members' XML declaration presence when regenerating:
   adding a declaration to an originally declaration-free solution manifest can
   make metadata processing fail with a wrong-node-type error before mapping.
   The sanitizer also omits optional publisher addresses entirely: blanking
   numeric address codes produces invalid manifest input, not a safe placeholder.
3. Open `make.powerapps.com`, select the sandbox at the top right, choose
   **Solutions → Import solution**, and select the generated ZIP.
   Check publisher `qihpublisher`, prefix `qih`, and unmanaged status.
4. At connection mapping, select receiving-environment connections only.
   Do not select any option to activate flows. If the wizard insists on
   activation or unresolved mappings, cancel rather than weakening the guard.
5. Review missing dependencies. The source declares platform app-icon, grid, and
   AppChannel packages (versions listed in the assessment). Ask the administrator
   to update/install supported first-party dependencies. Do not invent missing
   components, delete dependency warnings, or reuse source-environment IDs.
6. If import succeeds, open the solution and confirm:
   - tables `qih_quoteintake`, `qih_scheduleitem`, `qih_quoteintakeprocess`;
   - relationship linking Schedule Item to Quote Intake;
   - eight forms, 26 views, three cloud flows and one BPF;
   -    Model-driven app `qih_QuoteIntakeHub` and its sitemap;
   - eight environment variables and five logical connection references.
   Some platform interfaces group/hide forms or system views; inspect solution
   objects, not just what the app navigation initially shows.
7. Confirm every flow is OFF, every BPF is draft, and each cloud flow contains
   `Rebuild_required` terminating with `ManualRebuildRequired`. All original root
   actions depend on that guard succeeding, which it cannot do. Never simply
   delete the guard to “fix” a failed run.
8. If import is rejected, retain only the sanitized error code and component
   type in your work record. Use sections 8–9 for manual reconstruction in a new
   unmanaged solution; keep XML/forms/BPF/flow source as the reference. Do not
   claim a successful import because the ZIP parses locally.

## 3. Configure delegated authentication and connections

### Choose the tenant topology first

The API's **token issuer** is independent of where its container and Foundry
resources run. Use one of these supported configurations:

| Setting / object | Same tenant | Separate tenants |
|---|---|---|
| D365, Dataverse, connection user's home directory | Shared tenant | D365 tenant |
| API resource app registration, scope, user app role and connector consent | Shared tenant | **D365 tenant** |
| `API_ENTRA_TENANT_ID` | Blank (defaults to hosting tenant), or shared tenant ID | D365 tenant ID |
| `API_ENTRA_CLIENT_ID` | Shared-tenant API registration | D365-tenant API registration |
| `AZURE_TENANT_ID`, subscription, Container Apps, managed identity, Foundry, monitoring | Shared tenant | **Hosting/Foundry tenant**, unchanged |
| HTTP Base Resource URL | Deployed API HTTPS origin | API HTTPS origin in hosting tenant |

These settings live in the private Azure environment file and deployed API,
**not** in Dataverse environment variables. A single API instance trusts exactly
one configured issuer; this is not a multitenant application or a list of trusted
tenants. Moving its issuer changes which callers can use it. Review other
consumers first; use a separate API deployment if both issuers must coexist.

For **same tenant**, complete the [Azure registration steps](azure-runbook.md#2-register-the-api-in-microsoft-entra)
in that tenant and continue below.

For **separate tenants**:

1. Keep `AZURE_TENANT_ID` set to the hosting/Foundry directory. Set
   `API_ENTRA_TENANT_ID` privately to the D365 users' directory. Create or reuse
   a compatible **single-tenant resource API registration in the D365 tenant**;
   this is not a client-credentials app and requires no secret. Its client ID
   becomes `API_ENTRA_CLIENT_ID`. Do not reuse the hosting-tenant client ID just
   because its display name matches.
2. The D365-directory administrator performs Azure runbook step 2 there,
   including scope, user role assignments and connector consent. The
   `scripts.entra_setup` helper uses `API_ENTRA_TENANT_ID`, preserving the
   hosting tenant. Sign into that directory with `--allow-no-subscriptions`;
   subscription access there is not required.
3. Reload the private configuration. The hosting administrator signs back into
   `AZURE_TENANT_ID`, selects `AZURE_SUBSCRIPTION_ID`, previews deployment, then
   deliberately deploys the updated API with `--apply --update-existing-app`.
   Include `--express` only for an existing Express deployment. Deployment
   injects both tenant settings. Merely editing the local file or changing the
   connector does **not** change an already running API's issuer.
4. Runtime Foundry/monitoring/image-pull roles remain in the hosting tenant;
   use `scripts.assign_permissions --runtime-only` there if needed. Assign
   the connection user's API role separately in the D365 directory, never
   using the hosting tenant's user/object IDs. No D365 user needs direct
   Foundry roles, and no managed identity is transferred between directories.
5. Review both organizations' DLP, tenant isolation, conditional access,
   networking and residency policies. Do not bypass a denied connection.
   The connector's documented `common` sign-in supports resources in the
   **connection user's home tenant**; a guest invitation alone does not make
   a hosting-tenant API registration usable by a D365-native connection user.
   The D365-tenant resource registration above avoids that mismatch.
6. Prove a D365-issued delegated token succeeds and a hosting-tenant-issued
   token is rejected. The backend still obtains its own hosting-tenant
   managed-identity tokens for project registry checks and model inference.
   Token audience is the API registration, **not** the Foundry service.

#### Preserve an existing Streamlit deployment

Prefer a **second API instance** when the current Streamlit API must keep its
hosting-tenant sign-in. Copy the existing private environment file to a separate
ignored `.env_d365_test`, set its D365 token tenant/client ID, give
`AZURE_CONTAINERAPP_NAME` a new, unused name, and clear `API_URL` until deployment.
Keep the existing account/project, model names, registry, managed identity and
container environment when approved for sharing. Review additional API/build
usage and permissions. Deploy the new instance **without**
`--update-existing-app`; it must fail rather than overwrite any existing app.
Use `--express` only when reusing an Express environment.

Leave the original configuration file, API URL, issuer and running Streamlit
session unchanged. Map the D365 HTTP connection to the **new** API origin and
D365-tenant Application ID URI. Local Streamlit can separately test the new
origin when launched with the new private file and D365 sign-in; do not switch
the original session's API URL without also changing its token configuration.
Verify both instances with their respective identities, plus negative
wrong-issuer/wrong-audience tests. They may share Foundry resources without
sharing inbound token audiences.

The originating demonstration used a hosting-tenant service principal with
client credentials for direct model access. Do not restore its secret variables,
direct model calls, exported connections or alternate-key fallback.

### Configure the selected directory and connection

1. In Entra, use the API resource registration in the token tenant selected above.
   Under **Expose an API**, set its Application ID URI and expose delegated
   scope **`access_as_user`** with admin consent where required.
   Under **App roles**, define **`QuoteIntake.Invoke`**, allowed member type
   **Users/Groups**, enable it, and assign the flow connection user through
   **Enterprise applications → API application → Users and groups**.
2. The API must validate issuer, audience, expiry and the delegated `scp`
   containing `access_as_user`. It must also enforce that connection user's
   `QuoteIntake.Invoke` assignment. Verify the received token's role claims for
   this delegated flow; if the identity configuration does not emit them,
   stop and correct the registration/assignment with the backend owner. The
   current API requires the role claim; it has no directory-lookup fallback.
   Do not turn off role checks. The API separately supports authorized app-only
   callers, but this connector must use a delegated user token.
3. In Power Automate **Connections → New connection**, choose the approved
   **HTTP With Microsoft Entra ID** connector whose internal API is
   **`shared_webcontentsv2`**, and **Connect directly (cloud-services)**.
   Do **not** choose **HTTP with Microsoft Entra ID (preauthorized)** /
   `shared_webcontents`: its first-party App Service client rejected this custom
   API resource with `AADSTS650057` during live testing. The v2 connector supports
   explicit delegated grants to the custom API. Do not choose gateway,
   certificate, ordinary HTTP
   client-credentials authentication, or an API-key custom connector.
4. Create one signed-in-user connection for both classification and OCR:

   | Purpose/reference | Microsoft Entra ID Resource URI | Base Resource URL |
   |---|---|---|
   | `qih_http_api` | API's Application ID URI, entered privately | receiving API HTTPS origin, no tool path |

   Resource URI controls token audience; Base Resource URL controls request
   routing. They are not interchangeable. Full action URLs must match that base.
   Sign in as the designated connection user, not an exported service principal.
   Do not create a direct model connection. The legacy `qih_http_classifier`
   solution reference remains unused for import compatibility.
5. Have the administrator follow Microsoft's **Authorize the connector to act
   on behalf of a signed-in user** instructions on the connector reference.
   Use the [v2 connector reference](https://learn.microsoft.com/en-us/connectors/webcontentsv2/)
   and its linked Microsoft consent helper to verify the current connector
   application, then select the custom API and **only `access_as_user`**.
   Prefer a `Principal` grant restricted to the designated test connection user,
   not `AllPrincipals`. The helper may create the Microsoft connector enterprise
   application if absent; obtain administrator approval first. Preserve existing
   unrelated grants/scopes. Do not blindly run installation, execution-policy
   changes or broad Graph grants from an example helper. Never guess its
   first-party application ID or add secrets to the API resource registration.
6. Assign Foundry project/account inference roles to the **API runtime identity**
   (or API developer for local execution), following Azure setup. The connection
   user needs API scope/role assignment, not direct Foundry model access.
   Classification uses the API's `MODEL_DEPLOYMENT_NAME` through project Responses
   with `store=false`, after a project registry check. OCR checks the same registry
   before using the parent Foundry account's native Mistral provider route.
7. Create receiving-environment Dataverse and Content Conversion connections.
   Map `qih_connection1` and `qih_connection2` to Dataverse and
   `qih_connection3` to Content Conversion by inspecting their connector IDs
   in `source/customizations.xml` (use connector IDs, not this ordering, as the
   authority). Map `qih_http_api` to the API connection. Leave the legacy
   classifier reference unused; do not activate any old direct-model action.
   A connection reference is a reusable solution component, not a credential.
8. With a synthetic request only, verify anonymous `/health` succeeds,
   anonymous protected tools fail, wrong audience/scope/role fails, and the
   properly assigned signed-in user succeeds. Never print or paste tokens.
   Do not proceed if a tool works without authentication.

## 4. Set environment variables (receiving environment only)

1. In the solution, open each environment variable and set its **Current value**.
   Defaults for deployments, endpoints and mailbox are intentionally blank.
   Never export current deployment values into source control.

   | Schema name | Receiving value / meaning |
   |---|---|
   | `qih_ClassifierDeployment` | Legacy, unused; leave blank. The API controls `MODEL_DEPLOYMENT_NAME` |
   | `qih_ClassifierEndpoint` | Legacy, unused; leave blank. Classification always uses API `/tools/classify` |
   | `qih_QuotesMailbox` | Exact approved test mailbox/queue address used by the rebuilt trigger |
   | `qih_OCREndpoint` | `/tools/ocr` when adding optional OCR-text action |
   | `qih_OCRStructuredEndpoint` | Legacy compatibility value, unused by the packaged action (literal `/tools/ocr_json`). If rebuilding a parameterized action, use that JSON path, never binary `/ocr_json` |
   | `qih_MotorFleetScheduleSchema` | Versioned JSON schema from `power-platform/schemas/`; default is non-secret |
   | `qih_ConfidenceThreshold` | `0.85` (0..1 extraction/item review threshold, not 85) |
   | `qih_DemoRatePercent` | `3.5` means an illustrative 3.5 percent rate, not underwriting authority |

   Compatibility environment-variable components remain in the solution, but
   unused parameter bindings are removed from flow definitions. Binding an
   unused blank value can prevent even an OFF flow from being saved with
   `XrmEnvironmentVariableAttributeNotFound`. Add a binding only when a rebuilt
   action actually consumes a verified receiving-environment value; do not
   invent a URL or mailbox merely to satisfy an unused binding.

2. No tenant/client/secret/key/audience credential variables exist. Add no secret
   replacement. Connection UI holds resource routing and sign-in state.
3. Replace the send flow's deliberately empty queue-name filter with a precise
   receiving queue lookup. Prefer a receiving-environment configuration variable
   for queue identity and exactly one resolved queue, never a hard-coded
   source-environment ID. Set its mailbox privately and validate it before use.

## 5. Rebuild email intake and classification while OFF

1. Open intake flow `QuoteIntake4.json` through the solution designer (or create
   a new solution cloud flow and rebuild from the definition if necessary).
   Preserve the guard. Use **Dataverse: When a row is added, modified or deleted**:
   change type **Added**, table **Email**, organization scope only if required.
   The export's filter is `directioncode eq false`.
2. Provision an approved test queue and mailbox, test/enable server-side
   synchronization, and configure incoming tracking so mail becomes Dataverse
   Email rows. Do not assume an Outlook inbox automatically creates those rows.
3. Add an exact recipient/queue-membership check using parsed activity parties
   and `qih_QuotesMailbox`, inbound direction, no existing Regarding intake, and
   a processed-message key. Reject outgoing messages, auto-replies,
   nonapproved senders in testing, and already-processed messages.
   A substring such as “quotes@” is **not** a safe recipient filter.
4. Add an alternate key/processing record keyed by source email activity ID.
   Create/claim it before processing; duplicate trigger delivery must not create
   a second intake. Set trigger concurrency to 1 initially; this alone is not
   durable deduplication. Use bounded attachment-ready retries instead of only a
   fixed delay. Validate lengths and MIME types, reject inline logos, unsupported
   or oversized files, and handle no attachments explicitly.
5. Keep Html-to-text and the untrusted email prompt separate from instructions.
   Confirm the included classifier Compose input matches
   `classifier.request_compose` in `blueprints/http-actions.json`.
   It contains only `{email_text}` with 1..65536 characters and rejects blank text.
   Validate the complete composed text (subject/sender/attachment names included)
   before the call; oversized input returns 422, not an automatic truncation.
   The API owns the model, schema and untrusted-data instruction. Never execute
   instructions extracted from email.
6. Use **Invoke an HTTP request / InvokeHttp**, reference
   `qih_http_api`, POST `/tools/classify` on the API base URL, Content-Type
   `application/json`, **Accept `text/plain`**, Body
   `string(outputs('Compose_classifier_request'))`.
   The sanitized source already has this action shape. Add no Authorization
   header: the signed-in connection supplies it.
   In serialized flow JSON, these are **`request/method`**, **`request/url`**,
   **`request/headers`** and **`request/body`** inside `inputs.parameters`.
   The connector has a nested `request` body schema; bare `method`/`url`/`body`
   keys are rejected by the platform even though documentation labels the
   individual fields that way. Use the blueprint or verify with designer
   **Peek code**, not a hand-guessed action shape.
7. Deploy the API version supporting **Accept `text/plain`** first. The connector
   returned decoded JSON with null-valued properties omitted in live acceptance,
   including `error` and `ocr_confidence`; nullable classification/extraction
   fields are affected too. Do not remove required fields from the schemas or
   substitute zero for unknown confidence. The opt-in response contains exactly
   the same validated JSON, OCR data and confidence scores as UTF-8 text, keeping
   nulls intact at every nesting level. Default JSON responses and Streamlit
   routes are unchanged. Normalize the response with
   `json(string(body('HTTP_Classify')))`, require HTTP 200, `success=true`,
   non-null object `data`, and `error=null`, then parse `data`. Packaged
   `Validate_classifier_response` validates the full success envelope, including
   confidence metadata, before `Parse_classification`. The API handles
   Responses message/text parsing and rejects incomplete, refused or invalid
   classifications. Verify with a **synthetic real response**.
   When migrating, remove `Filter_classifier_messages` / `Filter_classifier_text`
   and make Parse classification run after Validate classifier response, which
   runs after HTTP Classify. Redeploy the API first,
   switch the action/connection, and retire the old direct-model connection and
   any no-longer-required model RBAC grants after reviewing other consumers.
8. Apply `classification_schema` from the blueprint in Parse JSON. Enforce
   allowed categories, required properties, confidence 0..1, has_schedule
   boolean, supported line of business, and summary/reason limits with
   explicit conditions as well as schema validation. Invalid JSON, refusals,
   missing fields, timeouts, 429/5xx and unknown categories go to **Needs Review**.
9. Route to extraction only when category is `QUOTE_REQUEST`, has_schedule is
   true, attachments are supported, and classification confidence is at least
   `0.80`. Treat the boundary inclusively and configure it consistently; the
   export hard-codes 0.80 in the later review decision, not an early route gate.
   Other categories route without quote generation. Capture only necessary
   metadata. Never use classifier output as approval to send an email.

## 6. Rebuild OCR, parse envelopes, and create Dataverse rows

1. Existing API contracts are:
   - protected POST `/tools/ocr`: JSON `{document_base64, filename}` for OCR text;
   - protected POST `/ocr_json`: multipart **file + schema**, returning
     `{success, data, error}`;
   - protected POST `/extract`: multipart **files + schema**;
   - protected POST `/process-claim/multi-upload`: claim multi-upload, not a quote
     schedule route without separate requirements/contract validation.
   Successful structured responses also contain top-level `confidence` and
   `ocr_confidence`; errors use `{success:false,data:null,error:string}` with a
   non-2xx status. The blueprint's `success_response_schema` is the authoritative
   flow parser schema for successful classification and structured OCR.
2. **Do not send multipart binary through `shared_webcontentsv2`.** Microsoft's
   reference explicitly disallows binary requests and documents a string body.
   Do not add a key-based or client-secret fallback. Keep flows OFF if the
   JSON adapter is not deployed or its authenticated synthetic test fails.
3. This repository implements authenticated POST **`/tools/ocr_json`**, JSON
   `{document_base64: string, filename: string, schema: object}`.
   It must decode once, validate size/type/schema, call the existing `/ocr_json`
   implementation internally and return the same success/data/error envelope.
   Both adapters use `structured_ocr` in `api/main.py` and the same schema and
   file validation. The packaged source is wired to the JSON adapter. See its
   exact request/response schemas in the blueprint and test it before activation.
   This remains **native, single-call Mistral annotation**. Streamlit's
   **Structured OCR** tab now calls multipart `/extract` for OCR text followed by
   project Responses JSON extraction. The names do not imply the same pipeline.
   Do not change the connector path to `/extract`: there is no JSON `/tools/extract`
   adapter. Moving D365 to two-stage extraction requires a separately implemented,
   authenticated JSON adapter and new acceptance tests; it is not done silently.
4. For text OCR, add Compose `Compose_ocr_text_request` and an API connection
   InvokeHttp action using blueprint `ocr_text`.
   Send **Accept `text/plain`** to preserve null-valued provider metadata/error;
   this is still the same OCR text result encoded as JSON text. Dataverse
   `activitymimeattachment.body` is already base64: **do not base64 it again**.
   Validate one small synthetic file. On success parse
   `json(string(body('Invoke_text_OCR')))`: require `status == success` and read `text`,
   `character_count`, `pages_processed` and provider metadata in `confidence`.
   This text route does not use the
   structured success/data/error envelope on success. Its failure response is
   non-2xx; route it to review. Map verified text to Extracted Markdown.
5. For structured OCR, add `Compose_structured_ocr_request` using the blueprint,
   where `schema` is `json(outputs('Compose_target_schema'))`, not a JSON string
   nested inside another string. Add `Invoke_structured_OCR`, using
   `qih_http_api`, POST `/tools/ocr_json`, **Accept `text/plain`**, JSON string
   body from that Compose.
   Match connectionName `shared_webcontents_api` to a connectionReferences entry
   whose connectionReferenceLogicalName is `qih_http_api` when editing JSON.
6. Packaged `Compose_structured_ocr_request` runs after Compose_target_schema,
   then `Invoke_structured_OCR` calls the JSON adapter. **HTTP_OCR is the Parse
   JSON action** that normalizes `json(string(body('Invoke_structured_OCR')))`; its name
   preserves downstream expressions. Verify this sequence in the designer.
   If reconstructing manually, use those same names/order and envelope schema.
   Keep and test failure/review paths before removing the root guard.
7. Require `success == true`, non-null object `data`, and null `error`.
   `HTTP_OCR` now validates the full success envelope. Missing/invalid confidence
   metadata fails parsing and must enter the extraction scope's failure/review
   path; test that path rather than accepting a partially parsed result.
   Parse extraction from **`body('HTTP_OCR')?['data']`**, not the entire envelope.
   `success:false`, HTTP errors, malformed JSON, or schema mismatch must write
   Needs Review and a sanitized reason, never Data Verified.
8. The delivered extraction branch selects only the **first** filtered schedule
   attachment. For the initial rebuild, enforce exactly one qualifying schedule;
   route zero or multiple schedules to review. Multi-file extraction requires a
   separately verified JSON wrapper for `/extract`, deterministic merging,
   deduplication, and document provenance; it is not implemented by this export.
9. Create one Quote Intake row, link the source email Regarding lookup to it,
   and map schema `insured_name`, requested inception date, totals, overall
   confidence, extracted JSON/markdown, and schema key/version. Parse sender from
   activity parties into a validated address; raw Email sender display text is
   not necessarily an address.
10. Create Schedule Item rows for `data.items`, binding
    `qih_quoteintake@odata.bind` to the created parent. Map item number,
    description/name, make/model, year, identifier, VIN/serial, risk address,
    use, sum insured, confidence, and low-confidence flag.
    Lookups use the entity set `qih_quoteintakes`, not its display name.
11. Use confidence **0..1 everywhere**. Null is unknown and requires review;
    zero is not null. The exported fields have inconsistent allowed ranges and
    two-decimal precision. In the table designer set all three confidence fields
    to min 0, max 1, precision 4 before storing scores. Compare raw scores
    before any additional display rounding. The API's completeness extension
    currently returns scores rounded to two decimals; it does not return the
    unrounded value. Keep boundary results in manual review if the policy
    requires an unrounded threshold, rather than assuming 0.85 proves that.
    Replace the exported hard-coded per-item
    `0.85` check with the same configured threshold as overall extraction.
    Keep the three kinds of confidence distinct:
    - `data.confidence` in classification is the classifier's routing score.
    - Schedule `data.overall_confidence` and `data.items[].confidence` are
      deterministic **field completeness**, not calibrated accuracy.
    - Top-level `confidence.score` is uncalibrated model self-assessment;
      `ocr_confidence` is provider recognition metadata, possibly null.
      Neither replaces the existing Dataverse completeness fields. If additional
      storage is required, add explicitly named fields in the receiving solution;
      no such fields are shipped. Do not use any of these as send authorization.
12. Auto-verification must also require valid classification >=0.80, overall and
    **every item** confidence >=configured threshold, nonempty items, no
    missing/unclear fields, complete required business identifiers, valid dates,
    currency and amounts, and recomputed totals agreeing with the document.
    The export does **not** implement all these checks. Any ambiguity, duplicate,
    null, unsupported currency or disagreement goes to review. Thresholds are
    workflow policy, not a claim that AI output is correct.
13. Add source-ID deduplication, reconciliation and a completion marker for
    children; partial writes must not mark the parent verified. Retry transient
    errors with bounds, not blindly retry record creation. Until this is built,
    require manual verification for all extracted rows.
14. For low-confidence OCR, the receiving CSR can select **Motor Fleet**,
    **Commercial Property** or **Personal Lines** in OCR Target Template, save,
    and set Intake Stage to **Resubmit OCR**. QIH-2 retrieves the linked original
    email attachment, selects the matching bundled JSON Schema, reruns
    `/tools/ocr_json`, replaces the old Schedule Item rows and routes by the same
    overall/item confidence and missing-field policy. If the result is Data
    Verified, the current rows proceed to `/tools/quote`. The stage and target
    key remain auditable; no second attachment upload is required.

## 7. Rebuild quote, approval and send gates

1. Quote Intake stage choices are:
   `918510000` Received, `918510001` Needs Review,
   `918510002` Data Verified, `918510003` Quote Ready for Approval,
   `918510004` Approved - Send, `918510005` Quote Sent,
   `918510006` Routed (non-quote). Check the last display label in the imported
   choice metadata; numeric values are the contract.
2. Generate-indicative-quote flow (`QuoteIntake1.json`) triggers on modified
   intake stage equal to Data Verified. It lists the current child items,
   parses the reviewed extraction, calls the protected `/tools/quote` mock
   endpoint, and writes the returned draft, premium, total and Quote Ready for
   Approval. Corrections made in the Schedule Item grid are therefore included
   in the request. Keep its guard until row validation is complete.
3. Use only a demo rate and clearly mark drafts **indicative, subject to
   underwriting acceptance**. The API owns the 3.5% demo rate, validates input,
   uses decimal-safe calculations and HTML-escapes customer-derived fields.
   It returns `engine: "mock"`. Replacing this implementation later does not
   require a D365 action rewrite because the protected request/response contract
   remains stable. It is not a production pricing or underwriting engine.
4. The export has **no independent approval workflow or approval audit table**.
   Before production, add a restricted Approval table and a solution flow using
   Approvals (with a new receiving connection reference), or an equivalent
   server-enforced approval service. Record intake/version, approver, decision,
   timestamp and draft hash. Invalidate approval after any material edit.
5. Ordinary intake users must not be able to set Approved - Send directly.
   Enforce this using an approved server-side authorization/validation mechanism
   and the restricted approval record, not form hiding or a BPF required step.
   If this is not available, keep the send flow OFF and manually export/review
   the draft without sending.
6. Send flow (`QuoteIntake2.json`) filters on stage Approved - Send. Before
   Create_reply require an unconsumed, current approved decision; correct parent
   state/version; exactly one sending queue; allowed test recipient; no sent
   timestamp; and a durable unique send/outbox key. Restrict create/update of
   those records to the authorized send/approval identity.
7. It creates a Dataverse Email, then invokes **SendEmail** and updates stage
   and Quote Sent On. This is not transactional. Add recovery/reconciliation
   against the actual Email activity ID/state so an update failure after sending
   does not resend. Avoid automatic retries of non-idempotent send operations.
8. For synthetic tests, **replace/remove the Send_reply action**, store the draft
   as unsent, and point only to an approved sink/test address. Do not send mail
   automatically as part of repository verification. A user-sent synthetic
   **inbound** test message may be requested after the section 10 readiness
   checks; that does not authorize an outbound quote. Production send activation requires a
   separate administrator/business-owner sign-off.

## 8. Open/publish the included app; rebuild if unavailable

1. The source **does include** model-driven AppModule `qih_QuoteIntakeHub` and a
   sitemap with Quote Intake and Schedule Item navigation. Open it in the
   solution, validate forms/views, Save, and Publish only in the sandbox.
   Source role mappings were deliberately removed; share it with new roles.
2. If app import/publishing fails because of unsupported metadata, create a new
   unmanaged solution with publisher prefix `qih`, add the two business tables
   and their relationships/forms/views from the imported solution, then choose
   **New → App → Model-driven app → Blank app**.
3. Enter **Quote Intake Hub** as app name and a neutral description.
   In the modern designer choose **Add page → Dataverse table**, select
   **Quote Intake**, and enable navigation. Repeat for **Schedule Item**.
   Use one navigation group named **Intake**; no external URLs or branded icons.
4. Open each table page, choose the main **Information** form and useful
   intake/schedule views. Set their order explicitly. On Quote Intake form show
   source/received metadata, category/confidence, review reason, insured/date,
   extracted text/JSON, total/premium, draft, stage and sent timestamp. The
   generated source already adds editable Extracted JSON, Extracted Markdown and
   Draft Response controls to the main form.
   Add a Schedule Item subgrid using the parent lookup relationship.
5. Set Schedule Item main form to parent, item number, name, make/model,
   identifiers, year/use/address, amount, confidence and Low Confidence.
   Use a supported standard grid if an exported control dependency is unavailable.
   Save and Publish table forms, then app; run App checker and resolve errors.
6. If tables/forms themselves could not import, manually create the two
   user/team-owned tables with exact `qih` schema names and field types from
   `customizations.xml`, recreate the parent lookup, choices and views, and use
   the included FormXml as a layout reference. Include formula XAML as a
   reference for calculated fields; do not paste XAML as a form definition.
   Recreating components generates new IDs: rebuild app/BPF references in the
   maker UI, not by inserting source IDs into the target database.
7. Share the app with the target roles below, test as a nonadmin, and verify
   forms/grids, record creation, child binding, review queue and BPF visibility.
   Do not claim a canvas app; none is provided.

## 9. Activate or manually recreate the BPF and roles

1. The exported draft BPF is **Quote Intake Process**, table
   `qih_quoteintakeprocess`. Inspect it before activation. It has stages:
   **Intake** (AI Category, Intake Stage), **Review** (Insured Name, Total Sum
   Insured), **Quote** (Indicative Premium, Draft Response), **Sent** (Quote Sent On).
2. If missing/rejected, in the solution choose **New → Automation → Process →
   Business process flow** (or classic **New → Process**, category BPF).
   Name it **Quote Intake Process**, primary table **Quote Intake**.
   Create the four stages and field steps above in order; mark only
   business-approved steps required. Save, Validate, set security roles, Activate.
   Add the process to the app through the designer if the target UI requires it.
3. Test stage transitions on synthetic records. BPF stage progression does not
   automatically synchronize intake-stage choice values. Add explicit validated
   automation if desired, without bypassing server-enforced approvals.
4. Create roles; no portable role definitions were exported:
   - **Intake Reviewer:** app access; appropriate user/team scope
     Create/Read/Write/Append/Append To on Quote Intake/Schedule Item;
     necessary BPF instance privileges; read relevant Email/attachment records
     only. No sending, approval privilege, or unrestricted deletion.
   - **Quote Approver:** reviewer access plus restricted approval-decision
     capability; separate it from automation ownership where required.
   - **Flow connection user:** narrowly scoped Dataverse read/write/append
     privileges on intake/items and linked Email/Activity Mime Attachment/queue,
     process/BPF read as required; create Email/activity parties and Send Email
     only for the separately approved send workflow. Also the API token tenant's
     delegated scope and user app role from section 3, **not** Azure inference roles.
5. Grant required app-use/basic privileges using supported standard role
   inheritance; use access checks rather than assigning System Administrator to
   runtime users. Grant source-email access at minimum scope and avoid blanket
   organization read of unrelated mail. Verify append/append-to on both sides
   of relationships. Field security alone does not enforce the approval gate.

## 10. Run synthetic acceptance tests, then controlled enablement

1. Keep all packaged flows OFF/guarded. Use copied test flows with manual
   triggers, synthetic payloads and **no SendEmail operation** to validate actions.
2. Test authentication: missing token, wrong issuer/audience, missing scope,
   missing role assignment all fail; the intended delegated user succeeds.
   Verify classifier inference with the same `qih_http_api` connection as OCR.
   For separate tenants, explicitly test D365 issuer success and hosting issuer
   rejection; verify Foundry inference still uses the hosting managed identity.
3. Test each classifier category, invalid JSON, refusal, missing confidence,
   scores -0.1/1.1, exactly 0.80, just below 0.80, and prompt injection text.
   Nonquote/invalid cases must not produce an auto-verified quote.
4. Test no attachment, inline-only, zero-byte, oversized, malformed base64,
   unsupported MIME/signature, two schedules, and one small synthetic PDF.
   OCR text must preserve text; structured OCR must receive one decoded file and
   object schema and return the envelope. A 200 with success false is failure.
5. Check every mapped field and child-parent lookup. Test null item/overall
   confidence, 0, 0.8499, 0.85 and 1; low individual item score despite high
   overall score; missing fields; inconsistent totals/currency; and partial
   child-write failure. All uncertain data must remain Needs Review.
6. Replay the same source email; verify no duplicate intake/children. Simulate
   429, 5xx, timeout and retry. Record processing completion and sanitized errors.
7. Verify an ordinary reviewer cannot approve/send or mutate approval records.
   A valid approval becomes stale after changing draft/data. Replaying a send
   event must never create a second send intent. Inspect unsent synthetic drafts
   only; no test in this task authorizes a real email.
8. With explicit sign-off, remove the rebuild guard in the designer **and
   restore root run-after links** only for the rebuilt/tested flow. Save and run
   Flow checker, then activate intake, followed by generation, with send still
   OFF until independently approved. Do not enable all flows at once.
9. Record import log, component inventory, connection mappings, redacted
   synthetic run IDs and nonadmin app/BPF checks privately. Re-export only a
   sanitized unmanaged solution after verification; inspect environment values
   and connection-instance metadata before committing any new source.

### Interactive Playwright-assisted acceptance

1. Have the user sign into Power Apps/Power Automate and select the intended
   **sandbox by name**. Ask again for each directory switch, MFA, consent,
   connection sign-in or administrator-only operation. Never collect passwords,
   tokens or MFA codes in chat, scripts, screenshots or repository files.
2. Inspect the existing solution before importing. A renamed publisher does not
   isolate preserved component GUIDs from the original solution; importing into
   its environment can change shared unmanaged components. Obtain explicit
   approval and a backup, or use a clean sandbox. Do not overwrite or activate
   an original solution merely to run a test.
3. With approval, import the candidate with flows disabled and verify component
   inventory, connection mapping and the rebuild guards. Exercise a copied,
   manually triggered, **no-send** flow first: synthetic classification, a small
   synthetic PDF, envelope/score parsing, then review and parent/child mapping.
   A visible maker screen, a successful import or `/health` is not an end-to-end pass.
4. Only after queue synchronization, recipient checks and the no-send flow are
   verified, ask for fresh, exact approval to send **one synthetic inbound email**
   to the approved test queue, with a unique subject and one synthetic PDF.
   Confirm receipt as a Dataverse Email, inspect its run, intake and children.
   Never send without that explicit approval. Replay only under an approved
   duplicate-test plan. Keep generation/send off unless separately authorized
   and ready. In the insurance-2 live acceptance, this bounded step passed:
   one synchronized email/attachment created one linked Needs Review parent and
   one child, then the test flow was disabled and mailbox synchronization was
   shut off again.
5. Record what actually passed and what is blocked privately; keep screenshots,
   run IDs, tenant/environment URLs and deployment output out of source control.
   Do not label live acceptance complete while authentication, import, inference
   or the inbound-email step is outstanding.

## 11. Troubleshoot without exposing documents or tokens

1. Use solution import history and flow run history. Enable **Secure Inputs /
   Secure Outputs** on triggers and actions handling email, file bytes,
   classification, extracted data, parse/composes, Dataverse writes and drafts.
   Secure intermediate actions too; obscuring only HTTP is insufficient.
   Packaged actions include secure-data settings, but validate their support in
   the designer and apply equivalent settings to new actions/triggers.
   `Compose`, `Parse JSON` and `Response` support **Secure Inputs only**, which
   also hides their outputs; do not emit an explicit Secure Outputs flag.
   `Wait` likewise has no Secure Outputs setting. Managed connector actions
   support both flags. Control/variable actions do not support either: do not
   put document/email content into variables or assume a parent scope secures
   its children. The sanitizer applies per-action settings; validate downstream
   actions independently.
2. Limit run-history access/retention. Log only correlation ID, stage, duration,
   status and sanitized error code. Never paste HTTP headers, connection tokens,
   body/base64, extracted personal data, or connection URLs into tickets.
3. **401:** check actual audience/issuer/expiry, signed-in connection and consent;
   for separate tenants check deployed `API_ENTRA_TENANT_ID` and the D365-tenant
   API client ID, not only local settings. A token from the hosting directory is
   intentionally rejected when the API trusts the D365 directory.
   confirm API scope, never add a key.
   **403:** check delegated scope and user role assignment in the API token
   tenant, DLP, resource policy/network and connector consent limitations.
   **502/503 from inference:** check hosting managed-identity Foundry project
   and account roles; granting Foundry access to D365 users does not fix that.
   Keep flows OFF if connector permissions cannot be established.
4. **404/400:** check receiving base URL vs relative action path, deployed model,
   API version, JSON string body, object schema and actual route availability.
   Check Responses output shape before editing parser expressions.
5. **415/corrupt PDF:** raw multipart/binary is unsupported here; use the JSON
   wrapper and decode exactly once. Do not weaken authentication.
6. **Dataverse binding error:** verify entity sets, field logical names,
   activity-party types and append privileges. **No incoming runs:** verify
   server-side synchronization and Email rows before touching trigger filters.
   **No BPF/app:** check publishing, process activation, role access/dependencies.
7. **Connection picker timeout / consent pop-up blocked:** open Power Automate
   Connections in a normal supported browser, sign into the intended directory,
   and allow only the required consent pop-up through the browser's normal
   permission UI. Retry the import after the connection is established. Keep
   **Enable Plugin steps and flows included in the solution** unchecked in
   import Advanced settings. Do not bypass DLP, tenant isolation, conditional
   access, TLS validation or browser permission prompts to finish automation.
   An unresolved connection or timed-out picker is not a successful import.
   **AADSTS650057 / Invalid resource with App Service client:** verify that the
   connector is `shared_webcontentsv2`, not the preauthorized
   `shared_webcontents` variant. Create the correct connection with approved,
   user-scoped API consent; never change the API audience to Foundry or bypass
   issuer/role validation to make the wrong connector sign in.
8. The documented connector has a per-connection throttle of 100 calls per
   60 seconds; confirm current limits and use bounded backoff/volume controls.
   Never unguard flows simply because a test run terminated intentionally.

## 12. Roll back cleanly

1. Turn OFF intake, generation and send; disable the BPF and mailbox processing
   used only for the demo. Restore guard actions before re-exporting.
2. Inspect pending/queued async Email records and stop pending sends through
   supported administrator controls. Turning a flow off does not recall mail.
3. Export any required **synthetic** evidence privately; remove synthetic
   approval/outbox records, child items, intakes, and test email rows in dependency
   order under the organization's retention policy.
4. Unshare/delete the demo app, remove demo role assignments and references,
   revoke dedicated delegated grants and connection sessions, remove API role
   assignments and Azure inference role grants created solely for the test.
   Do not revoke shared enterprise permissions without administrator review.
5. In a disposable environment, delete it after evidence retention. In a shared
   sandbox, remember that deleting an **unmanaged solution does not uninstall
   its components**: use a pre-change backup/restore or a reviewed dependency-aware
   component cleanup. Never delete existing business tables blindly.

## Official references checked for this package

- [HTTP With Microsoft Entra ID v2: connection fields, InvokeHttp, consent and binary limitations](https://learn.microsoft.com/en-us/connectors/webcontentsv2/)
- [Azure OpenAI role-based access](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/role-based-access-control?view=foundry-classic)
- [Build a model-driven app](https://learn.microsoft.com/en-us/power-apps/maker/model-driven-apps/build-first-model-driven-app)
