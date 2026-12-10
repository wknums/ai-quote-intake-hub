"""Reproduce the neutral, fail-closed unmanaged solution using Python's stdlib.

Never logs source names, source values, tokens, or exception messages.
`sanitize` reads an explicitly supplied local archive; `pack` needs only source/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath
from xml.dom import Node, expatbuilder, minidom
from xml.parsers.expat import ExpatError
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "source"
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
GUARD = "Rebuild_required"
REMOVED_SUFFIXES = {"mctenantid", "mcclientid", "mcclientsecret", "ocrkey", "foundryaudience"}
ENV_DEFAULTS = {"demoratepercent": "3.5", "confidencethreshold": "0.85"}
ENVELOPE = {
    "type": "object",
    "required": ["success", "data", "error"],
    "properties": {
        "success": {"type": "boolean"},
        "data": {"type": ["object", "null"]},
        "error": {"type": ["string", "null"]},
    },
}


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def descendants(node: Node, name: str) -> list:
    return list(node.getElementsByTagName(name))


def text(node: Node) -> str:
    return "".join(c.data for c in node.childNodes if c.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))


def set_text(node: Node, value: str) -> None:
    for child in list(node.childNodes):
        node.removeChild(child)
    if value:
        node.appendChild(node.ownerDocument.createTextNode(value))


def remove_nodes(doc: Node, names: tuple[str, ...]) -> None:
    for name in names:
        for node in descendants(doc, name):
            previous = node.previousSibling
            if previous is not None and previous.nodeType == Node.TEXT_NODE and previous.data.isspace():
                node.parentNode.removeChild(previous)
            node.parentNode.removeChild(node)


def walk_actions(actions: dict):
    for name, action in actions.items():
        yield name, action
        yield from walk_actions(action.get("actions", {}))
        yield from walk_actions(action.get("else", {}).get("actions", {}))
        for case in action.get("cases", {}).values():
            yield from walk_actions(case.get("actions", {}))
        yield from walk_actions(action.get("default", {}).get("actions", {}))


def xml_bytes(doc: minidom.Document) -> bytes:
    # minidom preserves prefixes used inside XAML type/expression strings.
    return doc.toxml(encoding="utf-8") + b"\n"


def add_connection(doc: minidom.Document, logical: str, display: str) -> None:
    parent = descendants(doc, "connectionreferences")[0]
    ref = doc.createElement("connectionreference")
    ref.setAttribute("connectionreferencelogicalname", logical)
    for tag, value in (
        ("connectionreferencedisplayname", display),
        ("connectorid", "/providers/Microsoft.PowerApps/apis/shared_webcontents"),
        ("iscustomizable", "1"), ("promptingbehavior", "0"),
        ("statecode", "0"), ("statuscode", "1"),
    ):
        child = doc.createElement(tag)
        set_text(child, value)
        ref.appendChild(child)
    parent.appendChild(ref)


def guard_flow(flow: dict) -> None:
    actions = flow["properties"]["definition"]["actions"]
    for action in actions.values():
        if not action.get("runAfter"):
            action["runAfter"] = {GUARD: ["Succeeded"]}
    actions[GUARD] = {
        "type": "Terminate",
        "inputs": {
            "runStatus": "Failed",
            "runError": {
                "code": "ManualRebuildRequired",
                "message": "Flows are intentionally blocked. Complete the authenticated rebuild runbook.",
            },
        },
        "runAfter": {},
    }


def wire_http_actions(flow: dict) -> None:
    """Keep the original data mapping, replacing binary transport with JSON."""
    actions = flow["properties"]["definition"]["actions"]
    if "HTTP_Classify" not in actions:
        return
    blueprint = json.loads((ROOT / "blueprints/http-actions.json").read_bytes())
    compose = actions["Compose_classifier_request"]
    compose["inputs"] = blueprint["classifier"]["request_compose"]["inputs"]
    actions["Parse_classification"]["inputs"]["schema"] = blueprint["classifier"]["classification_schema"]
    actions["Filter_classifier_messages"] = {
        "type": "Query", "inputs": {
            "from": "@json(body('HTTP_Classify'))?['output']",
            "where": "@equals(item()?['type'],'message')",
        }, "runAfter": {"HTTP_Classify": ["Succeeded"]},
    }
    actions["Filter_classifier_text"] = {
        "type": "Query", "inputs": {
            "from": "@first(body('Filter_classifier_messages'))?['content']",
            "where": "@equals(item()?['type'],'output_text')",
        }, "runAfter": {"Filter_classifier_messages": ["Succeeded"]},
    }
    actions["Parse_classification"]["inputs"]["content"] = "@json(first(body('Filter_classifier_text'))?['text'])"
    actions["Parse_classification"]["runAfter"] = {"Filter_classifier_text": ["Succeeded"]}
    flow["properties"]["connectionReferences"]["shared_webcontents_api"] = {
        "runtimeSource": "embedded",
        "connection": {"connectionReferenceLogicalName": "qih_http_api"},
        "api": {"name": "shared_webcontents"},
    }

    def replace_in_scope(siblings: dict) -> None:
        if "HTTP_OCR" in siblings:
            parser = siblings["HTTP_OCR"]
            compose_request = json.loads(json.dumps(blueprint["structured_ocr"]["request_compose"]))
            compose_request["runAfter"] = parser.get("runAfter", {})
            invoke = json.loads(json.dumps(blueprint["structured_ocr"]["invoke_action"]))
            invoke["runAfter"] = {"Compose_structured_ocr_request": ["Succeeded"]}
            siblings["Compose_structured_ocr_request"] = compose_request
            siblings["Invoke_structured_OCR"] = invoke
            parser["inputs"]["content"] = "@json(body('Invoke_structured_OCR'))"
            parser["runAfter"] = {"Invoke_structured_OCR": ["Succeeded"]}
        for action in list(siblings.values()):
            replace_in_scope(action.get("actions", {}))
            replace_in_scope(action.get("else", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                replace_in_scope(case.get("actions", {}))
            replace_in_scope(action.get("default", {}).get("actions", {}))

    replace_in_scope(actions)


def sanitize(archive: Path, destination: Path) -> dict[str, bytes]:
    canonical_schema = json.loads((ROOT.parent / "schemas" / "motor-fleet-schedule.json").read_bytes())
    with zipfile.ZipFile(archive) as original:
        entries = {}
        if sum(item.file_size for item in original.infolist()) > 64 * 1024 * 1024:
            raise ValueError("Unexpected archive size")
        for item in original.infolist():
            if item.is_dir():
                continue
            name = item.filename.replace("\\", "/")
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or ":" in name or name in entries:
                raise ValueError("Unsafe archive member")
            entries[name] = original.read(item)
    if len(entries) != 21:
        raise ValueError("Unexpected archive inventory")
    manifest = ET.fromstring(entries["solution.xml"])
    app = manifest.find(".//RootComponent[@type='80']")
    if app is None:
        raise ValueError("Expected app identity is absent")
    original_app = app.attrib["schemaName"]
    prefix, stem = original_app.split("_", 1)
    brand = re.sub(r"QuoteIntakeHub$", "", stem, flags=re.I)
    if not brand or brand == stem:
        raise ValueError("Cannot infer branding")
    original_bpf = next(
        e.attrib["schemaName"] for e in manifest.findall(".//RootComponent")
        if e.attrib.get("type") == "1" and brand.lower() in e.attrib.get("schemaName", "").lower()
    )
    brand_pattern = re.compile(re.escape(brand), re.I)
    bpf_pattern = re.compile(re.escape(original_bpf), re.I)
    identifiers: dict[str, str] = {}
    for payload in entries.values():
        for token in TOKEN.findall(payload.decode("utf-8-sig")):
            if prefix.lower() + "_" in token.lower() or brand.lower() in token.lower():
                renamed = bpf_pattern.sub("qih_quoteintakeprocess", token)
                renamed = re.sub(re.escape(original_app), "qih_QuoteIntakeHub", renamed, flags=re.I)
                renamed = re.sub(re.escape(prefix) + "_", "qih_", renamed, flags=re.I)
                renamed = brand_pattern.sub("Hub", renamed)
                identifiers[token] = renamed
            elif token.lower() == prefix.lower():
                identifiers[token] = "QIH"

    custom = minidom.parseString(entries["customizations.xml"])
    workflows = descendants(custom, "Workflow")
    file_map: dict[str, str] = {}
    for i, workflow in enumerate(workflows, 1):
        for field in ("JsonFileName", "XamlFileName"):
            for node in descendants(workflow, field):
                old = text(node).lstrip("/").replace("\\", "/")
                suffix = PurePosixPath(old).suffix
                file_map[old] = f"Workflows/QuoteIntake{i}{suffix}"
    for i, name in enumerate(n for n in entries if n.startswith("Formulas/")):
        file_map[name] = f"Formulas/QuoteIntakeFormula{i + 1}.xaml"
    # Logical connection references are solution components, not connection instances.
    refs = descendants(custom, "connectionreference")
    for i, ref in enumerate(refs, 1):
        old = ref.getAttribute("connectionreferencelogicalname")
        identifiers[old] = f"qih_connection{i}"

    def rename(value: str) -> str:
        for old, new in file_map.items():
            value = value.replace(old, new).replace(old.replace("/", "\\"), new)
        value = TOKEN.sub(lambda match: identifiers.get(match.group(), match.group()), value)
        return brand_pattern.sub("Hub", value)

    def transform_xml(payload: bytes) -> minidom.Document:
        # XAML CLR assembly namespace URIs contain spaces. minidom's default
        # namespace separator conflicts with these; lexical DOM keeps them intact.
        doc = expatbuilder.parseString(payload, namespaces=False)

        def visit(node: Node) -> None:
            if node.nodeType == Node.ELEMENT_NODE:
                # XAML member element names can contain logical identifiers.
                new_name = rename(node.nodeName)
                if new_name != node.nodeName:
                    doc.renameNode(node, node.namespaceURI, new_name)
                for key in list(node.attributes.keys()):
                    node.setAttribute(key, rename(node.getAttribute(key)))
            elif node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
                node.data = rename(node.data)
            for child in list(node.childNodes):
                visit(child)

        visit(doc)
        return doc

    def transform_json(value: object) -> object:
        if isinstance(value, dict):
            return {rename(k): transform_json(v) for k, v in value.items()}
        if isinstance(value, list):
            return [transform_json(v) for v in value]
        return rename(value) if isinstance(value, str) else value

    output: dict[str, bytes] = {}
    removed_defaults: list[str] = []
    for name, payload in entries.items():
        if name.startswith("environmentvariabledefinitions/"):
            node = ET.fromstring(payload)
            suffix = node.attrib["schemaname"].split("_", 1)[1].lower()
            default = node.findtext("defaultvalue", "")
            if suffix in REMOVED_SUFFIXES:
                if default:
                    removed_defaults.append(default)
                continue
            doc = transform_xml(payload)
            remove_nodes(doc, ("environmentvariablevalues", "environmentvariablevalue"))
            for value in descendants(doc, "defaultvalue"):
                if suffix == "motorfleetscheduleschema":
                    set_text(value, json.dumps(canonical_schema, separators=(",", ":")))
                    continue
                if suffix not in ENV_DEFAULTS and text(value):
                    removed_defaults.append(text(value))
                set_text(value, ENV_DEFAULTS.get(suffix, ""))
            for description in descendants(doc, "description"):
                for label in descendants(description, "label"):
                    label.setAttribute("description", "Configure in the receiving environment; see rebuild runbook.")
            new_name = rename(name)
            output[new_name] = xml_bytes(doc)
        elif name.endswith(".json"):
            flow = transform_json(json.loads(payload))
            props = flow["properties"]
            props.pop("templateName", None)
            definition = props["definition"]
            definition["parameters"] = {
                k: v for k, v in definition["parameters"].items()
                if v.get("metadata", {}).get("schemaName", "").split("_", 1)[-1].lower() not in REMOVED_SUFFIXES
            }
            for parameter in definition["parameters"].values():
                schema = parameter.get("metadata", {}).get("schemaName")
                if not schema:
                    continue
                suffix = schema.split("_", 1)[-1].lower()
                if suffix == "motorfleetscheduleschema":
                    parameter["defaultValue"] = json.dumps(canonical_schema, separators=(",", ":"))
                if suffix not in ENV_DEFAULTS and suffix != "motorfleetscheduleschema":
                    parameter["defaultValue"] = ""
                if "description" in parameter.get("metadata", {}):
                    parameter["metadata"]["description"] = "Receiving-environment configuration."
            for trigger in definition["triggers"].values():
                trigger.get("inputs", {}).get("parameters", {}).pop("subscriptionRequest/name", None)
            for _, action in walk_actions(definition["actions"]):
                if action.get("type") == "Http":
                    # Preserve downstream references; never retain exported authentication.
                    action.clear()
                    action.update({
                        "type": "ParseJson",
                        "inputs": {
                            "content": {"success": False, "data": None, "error": "Authenticated reconstruction required"},
                            "schema": ENVELOPE,
                        },
                    })
                inputs = action.get("inputs", {})
                if isinstance(inputs, dict):
                    for key in list(inputs):
                        if key.lower() == "authentication" and isinstance(inputs[key], dict):
                            del inputs[key]
            actions = definition["actions"]
            # Intake classifier: text-only InvokeHttp prototype, still blocked by guard.
            if "HTTP_Classify" in actions:
                old_flow = json.loads(payload)["properties"]["definition"]
                original_action = old_flow["actions"]["HTTP_Classify"]
                request_name = "Compose_classifier_request"
                actions[request_name] = {
                    "type": "Compose",
                    "inputs": transform_json(original_action["inputs"]["body"]),
                    "runAfter": transform_json(original_action.get("runAfter", {})),
                }
                actions["HTTP_Classify"] = {
                    "type": "OpenApiConnection",
                    "inputs": {
                        "host": {
                            "apiId": "/providers/Microsoft.PowerApps/apis/shared_webcontents",
                            "connectionName": "shared_webcontents_classifier",
                            "operationId": "InvokeHttp",
                        },
                        "parameters": {
                            "method": "POST",
                            "url": "@parameters('Classifier Endpoint (qih_ClassifierEndpoint)')",
                            "headers": {"Content-Type": "application/json"},
                            "body": "@string(outputs('Compose_classifier_request'))",
                        },
                        "authentication": "@parameters('$authentication')",
                    },
                    "runAfter": {request_name: ["Succeeded"]},
                }
                actions["Parse_classification"]["inputs"]["content"] = (
                    "@json(last(json(body('HTTP_Classify'))?['output'])?['content']?[0]?['text'])"
                )
                props["connectionReferences"]["shared_webcontents_classifier"] = {
                    "runtimeSource": "embedded",
                    "connection": {"connectionReferenceLogicalName": "qih_http_classifier"},
                    "api": {"name": "shared_webcontents"},
                }
                # Give the placeholder its original ordering; all references stay coherent.
                original_ocr = dict(walk_actions(old_flow["actions"]))["HTTP_OCR"]
                for action_name, action in walk_actions(actions):
                    if action_name == "HTTP_OCR":
                        action["runAfter"] = transform_json(original_ocr.get("runAfter", {}))
                # No queue display-name or recipient fragments from the source tenant.
                for trigger in definition["triggers"].values():
                    trigger.pop("conditions", None)
                definition["parameters"]["Quotes Mailbox (qih_QuotesMailbox)"] = {
                    "type": "String", "defaultValue": "",
                    "metadata": {"schemaName": "qih_QuotesMailbox"},
                }
            wire_http_actions(flow)
            # Queue lookup remains unusable until explicitly configured in the designer.
            for action_name, action in walk_actions(actions):
                if action_name == "List_queue":
                    action["inputs"]["parameters"]["$filter"] = "name eq ''"
                inputs = action.get("inputs")
                if isinstance(inputs, (dict, str)):
                    action.setdefault("runtimeConfiguration", {})["secureData"] = {
                        "properties": ["inputs", "outputs"]
                    }
            guard_flow(flow)
            output[file_map[name]] = json_bytes(flow)
        else:
            doc = transform_xml(payload)
            if name == "solution.xml":
                for tag, value in (("UniqueName", "AIQuoteIntakeHub"), ("Managed", "0")):
                    set_text(descendants(doc, "SolutionManifest")[0].getElementsByTagName(tag)[0], value)
                publisher = descendants(doc, "Publisher")[0]
                for node in descendants(publisher, "UniqueName"):
                    set_text(node, "qihpublisher")
                for node in descendants(publisher, "CustomizationPrefix"):
                    set_text(node, "qih")
                for node in descendants(publisher, "LocalizedName"):
                    node.setAttribute("description", "AI Quote Intake Hub Publisher")
                for node in descendants(publisher, "Description"):
                    node.setAttribute("description", "Neutral rebuild source.")
                for tag in ("EMailAddress", "SupportingWebsiteUrl"):
                    for node in descendants(publisher, tag):
                        set_text(node, "")
                for address in descendants(publisher, "Address"):
                    for child in list(address.childNodes):
                        if child.nodeType == Node.ELEMENT_NODE:
                            # AddressNumber is a schema ordinal, not personal data.
                            if child.nodeName != "AddressNumber":
                                set_text(child, "")
                names = descendants(doc, "SolutionManifest")[0]
                for node in names.childNodes:
                    if node.nodeType == Node.ELEMENT_NODE and node.nodeName in ("LocalizedNames", "Descriptions"):
                        for label in descendants(node, "LocalizedName") + descendants(node, "Description"):
                            label.setAttribute("description", "AI Quote Intake Hub")
            elif name == "customizations.xml":
                remove_nodes(doc, ("AppModuleRoleMaps",))
                for workflow in descendants(doc, "Workflow"):
                    category = text(descendants(workflow, "Category")[0])
                    for tag, value in (("StateCode", "0"), ("StatusCode", "1")):
                        set_text(descendants(workflow, tag)[0], value)
                    if category == "4":
                        workflow.setAttribute("Name", "Quote Intake Process")
                for node in descendants(doc, "LocalizedName"):
                    if "Hub Quote Intake Hub" in node.getAttribute("description"):
                        node.setAttribute("description", "AI Quote Intake Hub")
                    elif "Hub Quote Intake Process" in node.getAttribute("description"):
                        node.setAttribute("description", "Quote Intake Process")
                # Preserve source numeric semantics here; runbook requires range hardening.
                for ref in descendants(doc, "connectionreference"):
                    for display in descendants(ref, "connectionreferencedisplayname"):
                        set_text(display, "AI Quote Intake Hub connection")
                add_connection(doc, "qih_http_classifier", "AI Quote Intake Hub classifier (signed-in user)")
                add_connection(doc, "qih_http_api", "AI Quote Intake Hub API (signed-in user)")
            output[file_map.get(name, rename(name))] = xml_bytes(doc)

    combined = b"\n".join(output.values()).decode()
    if brand.lower() in combined.lower() or any(
        value and value in combined for value in removed_defaults
        if len(value) > 8 and value not in ("https://cognitiveservices.azure.com",)
    ):
        raise ValueError("Sanitization invariant failed")
    if any(brand.lower() in name.lower() for name in output):
        raise ValueError("Filename invariant failed")
    for relative, payload in output.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return output


def pack(source: Path, target: Path) -> str:
    files = sorted(
        (p for p in source.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(source).as_posix(),
    )
    if not files or any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError("Empty or unsafe source")
    if source.resolve() in target.resolve().parents:
        raise ValueError("Output must be outside source")
    for file in files:
        data = file.read_bytes()
        if file.suffix == ".json":
            json.loads(data)
        elif file.suffix in (".xml", ".xaml"):
            ET.fromstring(data)
        else:
            raise ValueError("Unsupported source member")
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file in files:
            info = zipfile.ZipInfo(file.relative_to(source).as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, file.read_bytes(), compresslevel=9)
    return hashlib.sha256(target.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sanitize_parser = sub.add_parser("sanitize")
    sanitize_parser.add_argument("--archive", required=True, type=Path)
    sanitize_parser.add_argument("--output", type=Path, default=SOURCE)
    pack_parser = sub.add_parser("pack")
    pack_parser.add_argument("--source", type=Path, default=SOURCE)
    pack_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "sanitize":
            if args.output.exists() and any(args.output.iterdir()):
                raise ValueError("Destination must be empty")
            result = sanitize(args.archive, args.output)
            print(f"Sanitized source members: {len(result)}; all workflows draft/off.")
        else:
            print(f"Package SHA256: {pack(args.source, args.output)}")
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, ExpatError, zipfile.BadZipFile):
        # Source paths, XML error context and parameter values can contain private data.
        print("Operation failed; no source content is logged. Check inputs and invariants.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
