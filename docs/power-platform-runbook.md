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
   `shared_webcontents` in the same business-data group. Confirm regional/cloud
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

1. In Entra, use the backend API's receiving-environment app registration.
   Under **Expose an API**, set its Application ID URI and expose delegated
   scope **`access_as_user`** with admin consent where required.
   Under **App roles**, define **`QuoteIntake.Invoke`**, allowed member type
   **Users/Groups**, enable it, and assign the flow connection user through
   **Enterprise applications → API application → Users and groups**.
2. The API must validate issuer, audience, expiry and the delegated `scp`
   containing `access_as_user`. It must also enforce that connection user's
   `QuoteIntake.Invoke` assignment. Verify the received token's role claims for
   this delegated flow; if the identity configuration does not emit them, the
   backend owner must implement a supported assignment check. Do not turn off
   role checks or accept app-only tokens as a shortcut.
3. In Power Automate **Connections → New connection**, choose the approved
   **HTTP with Microsoft Entra ID (preauthorized)** connector whose internal API is
   **`shared_webcontents`**, and **Log in with Microsoft Entra ID (EntraAuth)**.
   Do not choose gateway, certificate, deprecated default, ordinary HTTP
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
   Its documented admin-consent helper can select a custom API and
   `access_as_user`; grant only required delegated permissions to the actual
   connector enterprise application shown in your tenant. Stop if the selected
   connector cannot consent to the API. Do not guess its first-party application ID.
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
   | `qih_OCRStructuredEndpoint` | `/tools/ocr_json`, implemented by this repository; never point InvokeHttp at binary `/ocr_json` |
   | `qih_MotorFleetScheduleSchema` | Versioned JSON schema from `power-platform/schemas/`; default is non-secret |
   | `qih_ConfidenceThreshold` | `0.85` (0..1 extraction/item review threshold, not 85) |
   | `qih_DemoRatePercent` | `3.5` means an illustrative 3.5 percent rate, not underwriting authority |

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
   The API owns the model, schema and untrusted-data instruction. Never execute
   instructions extracted from email.
6. Use **Invoke an HTTP request / InvokeHttp**, reference
   `qih_http_api`, POST `/tools/classify` on the API base URL, Content-Type
   `application/json`, Body `string(outputs('Compose_classifier_request'))`.
   The sanitized source already has this action shape. Add no Authorization
   header: the signed-in connection supplies it.
7. The documented connector response is string. Normalize it with
   `json(body('HTTP_Classify'))`, require HTTP 200, `success=true`,
   non-null `data`, and `error=null`, then parse `data`. The API handles
   Responses message/text parsing and rejects incomplete, refused or invalid
   classifications. Verify with a **synthetic real response**.
   When migrating, remove `Filter_classifier_messages` / `Filter_classifier_text`
   and make Parse classification run after HTTP Classify. Redeploy the API first,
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
2. **Do not send multipart binary through `shared_webcontents`.** Microsoft's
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
4. For text OCR, add Compose `Compose_ocr_text_request` and an API connection
   InvokeHttp action using blueprint `ocr_text`. Dataverse
   `activitymimeattachment.body` is already base64: **do not base64 it again**.
   Validate one small synthetic file. On success parse
   `json(body('Invoke_text_OCR'))`: require `status == success` and read `text`,
   `character_count` and `pages_processed`. This text route does not use the
   structured success/data/error envelope on success. Its failure response is
   non-2xx; route it to review. Map verified text to Extracted Markdown.
5. For structured OCR, add `Compose_structured_ocr_request` using the blueprint,
   where `schema` is `json(outputs('Compose_target_schema'))`, not a JSON string
   nested inside another string. Add `Invoke_structured_OCR`, using
   `qih_http_api`, POST `/tools/ocr_json`, JSON string body from that Compose.
   Match connectionName `shared_webcontents_api` to a connectionReferences entry
   whose connectionReferenceLogicalName is `qih_http_api` when editing JSON.
6. Packaged `Compose_structured_ocr_request` runs after Compose_target_schema,
   then `Invoke_structured_OCR` calls the JSON adapter. **HTTP_OCR is the Parse
   JSON action** that normalizes `json(body('Invoke_structured_OCR'))`; its name
   preserves downstream expressions. Verify this sequence in the designer.
   If reconstructing manually, use those same names/order and envelope schema.
   Keep and test failure/review paths before removing the root guard.
7. Require `success == true`, non-null object `data`, and null `error`.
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

## 7. Rebuild quote, approval and send gates

1. Quote Intake stage choices are:
   `918510000` Received, `918510001` Needs Review,
   `918510002` Data Verified, `918510003` Quote Ready for Approval,
   `918510004` Approved - Send, `918510005` Quote Sent,
   `918510006` Routed (non-quote). Check the last display label in the imported
   choice metadata; numeric values are the contract.
2. Generate-indicative-quote flow (`QuoteIntake1.json`) triggers on modified
   intake stage equal to Data Verified. It lists child items, totals sum insured,
   computes `total * (DemoRatePercent / 100)`, and writes a draft, premium and
   Quote Ready for Approval. Keep its guard until row validation is complete.
   Serialize its total-accumulation loop; never enable parallel increments.
3. Use only a demo rate and clearly mark drafts **indicative, subject to
   underwriting acceptance**. Validate rounding/currency and HTML-encode all
   customer-derived fields before generating HTML. The exported flow is not
   a production pricing or underwriting engine.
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
   as part of repository verification. Production send activation requires a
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
   extracted text/JSON, total/premium, draft, stage and sent timestamp.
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
     only for the separately approved send workflow. Also the Entra scope/role
     and Azure inference role from section 3.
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
   Verify classifier inference with its separately consented connection.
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

## 11. Troubleshoot without exposing documents or tokens

1. Use solution import history and flow run history. Enable **Secure Inputs /
   Secure Outputs** on triggers and actions handling email, file bytes,
   classification, extracted data, parse/composes, Dataverse writes and drafts.
   Secure intermediate actions too; obscuring only HTTP is insufficient.
   Packaged actions include secure-data settings, but validate their support in
   the designer and apply equivalent settings to new actions/triggers.
2. Limit run-history access/retention. Log only correlation ID, stage, duration,
   status and sanitized error code. Never paste HTTP headers, connection tokens,
   body/base64, extracted personal data, or connection URLs into tickets.
3. **401:** check actual audience/issuer/expiry, signed-in connection and consent;
   confirm API scope, never add a key.
   **403:** check delegated scope, user role assignment, Azure OpenAI User role,
   DLP, resource policy/network, connector preauthorization/consent limitations.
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
7. The documented connector has a per-connection throttle of 100 calls per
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

- [HTTP with Microsoft Entra ID: connection fields, InvokeHttp, consent and binary limitations](https://learn.microsoft.com/en-us/connectors/webcontents/)
- [Azure OpenAI role-based access](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/role-based-access-control?view=foundry-classic)
- [Build a model-driven app](https://learn.microsoft.com/en-us/power-apps/maker/model-driven-apps/build-first-model-driven-app)
