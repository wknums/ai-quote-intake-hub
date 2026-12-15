# D365 quote intake: minimal end-to-end runbook

This is the shortest path to reproduce the working quote-intake flow in a new
environment. It uses the same stages and human decision points as the original
implementation, but the rating system is an explicit protected mock API that can
later be replaced without redesigning the Power Automate flow.

## 1. Prepare the shared mailbox and queue

1. Create or select one Exchange shared mailbox, for example
   `quotes@<tenant-domain>`. Grant the receiving administrator/CSR mailbox
   access as required.
2. In Dataverse, create one **public queue**. Set its incoming address to the
   shared mailbox and convert incoming email to activities.
3. Approve and **Test & Enable** the queue mailbox. Require both Incoming Email
   Status and Outgoing Email Status to be **Success**. A single Exchange mailbox
   can be synchronized by only one Dataverse organization; set its methods to
   **None** in any previous organization before enabling the new one.
4. Keep **Appointments, Contacts, and Tasks** set to **None** for a queue
   mailbox. Keep **Delete Emails after Processing = No** for traceability.

## 2. Import and configure the solution

1. Build and import
   `power-platform\build\AIQuoteIntakeHub_unmanaged.zip` with all flows OFF.
2. Map both `qih_http_api` actions to one connected
   **HTTP With Microsoft Entra ID** `shared_webcontentsv2` connection.
3. Set the `qih_QuotesMailbox` environment variable to the shared mailbox
   address. Set `qih_ConfidenceThreshold` to `0.85`.
4. Confirm the protected API deployment includes:
   - `POST /tools/classify`
   - `POST /tools/ocr_json`
   - `POST /tools/quote`
5. The D365 connection must have delegated `access_as_user` and the
   `QuoteIntake.Invoke` user app role. Do not add an Authorization header.

## 3. Publish the app and assign the reviewer role

Publish **AI Quote Intake Hub** and share it with a normal D365 user.

Assign:

- Basic User.
- A dedicated Quote Intake reviewer role with only the required
  Create/Read/Write/Append/Append To permissions on Quote Intake and Schedule
  Item, plus BPF read where required.
- No System Administrator, delete, Share, Assign, or direct email-send
  privilege is needed for the manual reviewer.

The main form exposes:

- original Email timeline;
- extracted Markdown and editable, indented Extracted JSON (the validated
  `data` object is unchanged);
- OCR Target Template dropdown (Motor Fleet, Commercial Property or Personal
  Lines);
- editable Schedule Item grid;
- review reason, confidence and stage;
- total/premium and editable Draft Response.

## 4. End-to-end automation

Activate the flows in this order:

1. **QIH-1 Email intake, classify & extract**
2. **QIH-2 Generate indicative quote**
3. **QIH-3 Send approved quote**

Keep the last flow OFF until the draft review test is complete.

### Quote request

1. A broker sends a quote request with one PDF schedule to the configured
   shared mailbox.
2. The intake flow only subscribes to inbound Email rows whose `To` recipients
   contain `qih_QuotesMailbox`.
3. Classification creates a Quote Intake and links the Email. Only a quote
   request with a qualifying schedule invokes OCR.
4. If overall extraction confidence, item confidence, classification confidence,
   required identifiers and missing-field checks meet the threshold, the intake
   moves to **Data Verified**.
5. The quote flow reads the reviewed parent and current Schedule Item rows,
   calls `/tools/quote`, and writes the returned premium/draft. It moves the
   intake to **Quote Ready for Approval**.

The mock API is intentionally deterministic: 3.5% of the sum insured in ZAR,
strict input validation, HTML-escaped draft output and an `engine: "mock"`
response. Production replaces the endpoint implementation, not the D365
contract.

### Low confidence or extraction failure

1. The intake remains **Needs Review** and contains the sanitized reason.
2. The CSR opens the linked Email/timeline, reviews Extracted JSON and Markdown,
   corrects parent fields and Schedule Item rows, then saves.
3. The CSR sets the stage to **Data Verified**. That change resubmits the
   corrected D365 data to `/tools/quote`.
4. A successful quote returns to **Quote Ready for Approval**.

To OCR the same original attachment with a different target template:

1. Keep the linked Email on the intake; do not upload another copy.
2. Choose the appropriate **OCR Target Template** on the intake and save.
3. Set **Intake Stage = Resubmit OCR** and save.
4. QIH-2 resolves the linked Email's first qualifying attachment, runs
   `/tools/ocr_json` with the selected schema, removes the previous Schedule
   Item rows, and creates the replacement extraction rows.
5. The result routes to **Data Verified** when all configured confidence and
   missing-field checks pass; otherwise it returns to **Needs Review** with the
   selected template named in the reason.
6. If Data Verified, the same QIH-2 run path automatically calls `/tools/quote`
   again using the replacement rows.

The picker changes the target template only; it does not replace the original
Email or attachment. Supported template metadata is in
`power-platform/blueprints/schedule-templates.json`.

Schedule Item rows are the item-level source of truth for manual corrections.
Edited parent fields and reviewed JSON metadata provide the remaining request
context. Invalid JSON, missing/zero/negative values or quote API failure return
the record to Needs Review.

### CSR approval and send

1. The CSR reviews/edits Draft Response and verifies recipient, premium, totals
   and all schedule items.
2. The CSR explicitly sets **Approved - Send**.
3. The send flow rejects incomplete, previously sent or unconfigured records.
4. Otherwise it resolves the approved queue by `qih_QuotesMailbox`, creates a
   Dataverse outgoing Email regarding the intake, invokes `SendEmail`, and
   records Quote Sent On and turnaround.
5. All outbound acceptance must be explicitly approved for the test sender and
   receiver. A successful intake/OCR run does not authorize an outbound quote.

## 5. Minimal acceptance

Run these in order:

1. Nonquote email: classified, no OCR or quote.
2. Clean quote PDF: reaches Quote Ready for Approval with one or more children,
   total, premium and draft.
3. Low-confidence/unclear PDF: remains Needs Review.
4. CSR edits a row and sets Data Verified: new quote returns to review.
5. As nonadmin, review Draft Response and set Approved - Send only after explicit
   approval: reply appears in the D365 timeline and the requester mailbox.
6. Read back Quote Sent On and disable test/sending flows or preserve their
   intended production ownership after sign-off.

## 6. Repeated deployment rule

Never copy real endpoints, tenant IDs, mailbox addresses, connection IDs or
tokens into repository source. Store only receiving-environment values in
private `.env_<environment>` files or Dataverse environment-variable values.
The importable solution remains guarded/OFF until every acceptance step above is
passed.
