# AI Quote Intake Hub — Power Platform source

This is a neutral **unmanaged classic solution source tree**, not a PAC-unpacked
project and not a working deployed application. `source/solution.xml` and
`source/customizations.xml` are directly packable solution files.

The export really contains a model-driven app, sitemap, three tables, eight
forms, 26 views, three cloud flows, a BPF and formula XAML. There is no canvas app.
All workflows are draft/off; all cloud flows contain a terminating rebuild guard.
Never remove it until the [runbook](../docs/power-platform-runbook.md) gates pass.

## Rebuild the archive

From the repository root, Python 3.11+ with its standard library:

**PowerShell**

```powershell
python power-platform\scripts\package_solution.py pack --output power-platform\build\AIQuoteIntakeHub_unmanaged.zip
python -m unittest discover -s tests -p test_power_platform.py -v
```

**Git Bash on Windows**

```bash
python power-platform/scripts/package_solution.py pack --output power-platform/build/AIQuoteIntakeHub_unmanaged.zip
python -m unittest discover -s tests -p test_power_platform.py -v
```

These offline commands do not need an environment file or Azure sign-in. For
Azure/API operations, first [select and load the chosen environment file](../docs/azure-runbook.md#3-create-one-private-configuration-file-per-environment)
in each terminal using its PowerShell or Git Bash block. Dataverse environment
variables and connector sign-ins still need the maker/admin steps in the runbook.

The command sorts entries, fixes ZIP timestamps/permissions, and validates every
JSON/XML member. Repeating it with unchanged source produces identical bytes on
the same Python/zlib toolchain. ZIP byte equality across different zlib releases
is not guaranteed; source-member bytes are authoritative.
No binary archive is shipped: local parse/pack success is **not** Dataverse
import certification. Generate a candidate and import into a disposable
environment with every flow OFF. See the runbook for import dependencies and
manual app/BPF reconstruction if the receiving platform rejects the metadata.

To recreate the neutral source from an original archive, use the matching shell
block below, replacing both private paths. The output must be an empty directory.
The sanitizer does not log source names or values. Do not copy the original
archive into this repository.

**PowerShell**

```powershell
python power-platform\scripts\package_solution.py sanitize --archive "C:\private\local-export.zip" --output "C:\private\neutral-source"
```

**Git Bash on Windows**

```bash
python power-platform/scripts/package_solution.py sanitize --archive "C:/private/local-export.zip" --output "C:/private/neutral-source"
```

Branding is inferred from component metadata, never embedded as a forbidden-name
literal. The script renames identifier tokens and file references, not GUIDs.
The sanitizer expects the inspected 21-member export; a different export requires
fresh assessment. Optional `POWER_PLATFORM_ORIGINAL_ARCHIVE` enables local-only
reproduction/sensitive-value tests against an external original archive.

## Contents

- `source/`: 16 sanitized XML/JSON/XAML files, including eight environment variables.
- `blueprints/http-actions.json`: exact signed-in-user HTTP action contracts,
  stricter classifier schema, and the implemented structured OCR JSON adapter.
- `schemas/motor-fleet-schedule.schema.json`: synchronized copy of the API's
  canonical `schemas/motor-fleet-schedule.json`, including completeness scoring.
- `NOTICE.md` / `LICENSE.upstream.txt`: upstream attribution and license.

Five logical connection references remain: three renamed source references plus
two `shared_webcontents` references. Only `qih_http_api` is used; the old
`qih_http_classifier` reference and classifier endpoint/deployment variables
remain unused for import compatibility. They carry
no connection-instance IDs or sign-ins. Environment-specific endpoints,
deployment, and mailbox defaults are blank. Credential-related variables are
deleted, not merely emptied.

Classification and structured OCR use `shared_webcontents` / `InvokeHttp` with
the same signed-in-user API reference. Classification sends `{email_text}` to
`/tools/classify`; the backend controls the Foundry model and validates its output.
The flow sends JSON/base64 to the implemented
`/tools/ocr_json` adapter, not binary multipart. Both actions parse the
`success,data,error` envelope. OCR text has a separate optional
action blueprint. Connections, import, business guards and tenant behavior still
need the runbook's acceptance checks before activation.
