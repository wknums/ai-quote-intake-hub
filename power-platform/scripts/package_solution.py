"""Reproduce the neutral, fail-closed unmanaged solution using Python's stdlib.

Never logs source names, source values, tokens, or exception messages.
`sanitize` reads an explicitly supplied local archive; `pack` needs only source/.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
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


def add_review_form_section(doc: minidom.Document) -> None:
    for entity in descendants(doc, "Entity"):
        name = entity.getElementsByTagName("Name")
        if not name or text(name[0]) != "qih_QuoteIntake":
            continue
        forms = list(entity.getElementsByTagName("systemform"))
        anchor_form = None
        anchor = None
        for form in forms:
            candidate = next(
                (node for node in descendants(form, "section")
                 if node.getAttribute("name") == "null_section_5"),
                None,
            )
            if candidate is not None:
                anchor_form, anchor = form, candidate
                break
        if anchor is None or anchor_form is None:
            return
        existing = descendants(anchor_form, "control")
        if any(node.getAttribute("datafieldname") == "qih_extractedjson" for node in existing):
            return
        fields = (
            ("qih_ocr_target", "d63cf10d-54c4-4ef4-8e2e-3bba4474a101",
             "qih_ocrtargettemplate", "OCR Target Template", "{3EF39988-22BB-4F0B-BBBE-64B5A3748AEE}",
             "{998d1d8e-5f3e-4a7e-9d8e-67f5d1f0c541}", "1"),
            ("qih_draft_review", "2d8df1d9-a1e8-45fa-a5e1-0f43ebf4e2ec",
             "qih_draftresponse", "Draft Response", "{E0DECE4B-6FC8-4A8F-A065-082708572369}",
             "{fdb7e2ae-5f3f-4af4-8550-6d6edb2b4c37}", "2"),
            ("qih_json_review", "58a37f5e-91b0-4ed1-9787-fd8e4dbe7628",
             "qih_extractedjson", "Extracted JSON", "{E0DECE4B-6FC8-4A8F-A065-082708572369}",
             "{cf8fb3d0-bd34-4bfe-9e31-c8dd17e8b502}", "2"),
            ("qih_markdown_review", "755b9c17-cf4f-4a0f-96d3-c8dcaeb26dc7",
             "qih_extractedmarkdown", "Extracted Markdown", "{E0DECE4B-6FC8-4A8F-A065-082708572369}",
             "{6c1b3fca-dd83-4c50-8d65-8f6bb6d99251}", "2"),
        )
        for section_name, section_id, field, caption, class_id, cell_id, rowspan in fields:
            section = doc.createElement("section")
            for key, value in {
                "name": section_name,
                "id": section_id,
                "IsUserDefined": "1",
                "locklevel": "0",
                "showlabel": "false",
                "showbar": "false",
                "layout": "varwidth",
                "celllabelalignment": "Left",
                "celllabelposition": "Left",
                "columns": "1",
                "labelwidth": "115",
            }.items():
                section.setAttribute(key, value)
            labels = doc.createElement("labels")
            label = doc.createElement("label")
            label.setAttribute("description", caption)
            label.setAttribute("languagecode", "1033")
            labels.appendChild(label)
            section.appendChild(labels)
            rows = doc.createElement("rows")
            row = doc.createElement("row")
            cell = doc.createElement("cell")
            for key, value in {
                "locklevel": "0",
                "id": cell_id,
                "rowspan": rowspan,
                "colspan": "1",
                "auto": "false",
            }.items():
                cell.setAttribute(key, value)
            cell_labels = doc.createElement("labels")
            cell_label = doc.createElement("label")
            cell_label.setAttribute("description", caption)
            cell_label.setAttribute("languagecode", "1033")
            cell_labels.appendChild(cell_label)
            cell.appendChild(cell_labels)
            control = doc.createElement("control")
            control.setAttribute("id", field)
            control.setAttribute("classid", class_id)
            control.setAttribute("datafieldname", field)
            control.setAttribute("disabled", "false")
            cell.appendChild(control)
            row.appendChild(cell)
            rows.appendChild(row)
            section.appendChild(rows)
            anchor.parentNode.insertBefore(section, anchor)
        return


def add_ocr_resubmit_metadata(doc: minidom.Document) -> None:
    quote_entity = next(
        (
            entity for entity in descendants(doc, "Entity")
            if any(text(node) == "qih_QuoteIntake" for node in entity.getElementsByTagName("Name"))
        ),
        None,
    )
    if quote_entity is None:
        return
    attributes = quote_entity.getElementsByTagName("attributes")[0]
    existing = {
        text(node)
        for node in descendants(attributes, "Name")
        if text(node)
    }
    if "qih_ocrtargettemplate" not in existing:
        fragment = minidom.parseString(
            """<attribute PhysicalName="qih_OCRTargetTemplate">
  <Type>picklist</Type>
  <Name>qih_ocrtargettemplate</Name>
  <LogicalName>qih_ocrtargettemplate</LogicalName>
  <RequiredLevel>none</RequiredLevel>
  <DisplayMask>ValidForAdvancedFind|ValidForForm|ValidForGrid</DisplayMask>
  <ImeMode>auto</ImeMode>
  <ValidForUpdateApi>1</ValidForUpdateApi>
  <ValidForReadApi>1</ValidForReadApi>
  <ValidForCreateApi>1</ValidForCreateApi>
  <IsCustomField>1</IsCustomField>
  <IsAuditEnabled>1</IsAuditEnabled>
  <IsSecured>0</IsSecured>
  <IntroducedVersion>1.0.0.0</IntroducedVersion>
  <IsCustomizable>1</IsCustomizable>
  <IsRenameable>1</IsRenameable>
  <CanModifySearchSettings>1</CanModifySearchSettings>
  <CanModifyRequirementLevelSettings>1</CanModifyRequirementLevelSettings>
  <CanModifyAdditionalSettings>1</CanModifyAdditionalSettings>
  <SourceType>0</SourceType>
  <IsGlobalFilterEnabled>0</IsGlobalFilterEnabled>
  <IsSortableEnabled>0</IsSortableEnabled>
  <CanModifyGlobalFilterSettings>1</CanModifyGlobalFilterSettings>
  <IsDataSourceSecret>0</IsDataSourceSecret>
  <AutoNumberFormat/>
  <IsSearchable>1</IsSearchable>
  <IsFilterable>0</IsFilterable>
  <IsRetrievable>0</IsRetrievable>
  <IsLocalizable>0</IsLocalizable>
  <AppDefaultValue>918510100</AppDefaultValue>
  <optionset Name="qih_quoteintake_qih_ocrtargettemplate">
    <OptionSetType>picklist</OptionSetType>
    <IntroducedVersion>1.0.0.0</IntroducedVersion>
    <IsCustomizable>1</IsCustomizable>
    <ExternalTypeName/>
    <displaynames><displayname description="OCR Target Template" languagecode="1033"/></displaynames>
    <Descriptions><Description description="" languagecode="1033"/></Descriptions>
    <options>
      <option value="918510100" ExternalValue="" IsHidden="0"><labels><label description="Motor Fleet" languagecode="1033"/></labels><Descriptions><Description description="" languagecode="1033"/></Descriptions></option>
      <option value="918510101" ExternalValue="" IsHidden="0"><labels><label description="Commercial Property" languagecode="1033"/></labels><Descriptions><Description description="" languagecode="1033"/></Descriptions></option>
      <option value="918510102" ExternalValue="" IsHidden="0"><labels><label description="Personal Lines" languagecode="1033"/></labels><Descriptions><Description description="" languagecode="1033"/></Descriptions></option>
    </options>
  </optionset>
  <displaynames><displayname description="OCR Target Template" languagecode="1033"/></displaynames>
  <Descriptions><Description description="CSR-selected schema used when resubmitting the original attachment to OCR." languagecode="1033"/></Descriptions>
</attribute>"""
        ).documentElement
        attributes.appendChild(doc.importNode(fragment, True))
    intake_stage = next(
        (
            attribute for attribute in descendants(attributes, "attribute")
            if any(text(node) == "qih_intakestage" for node in attribute.getElementsByTagName("Name"))
        ),
        None,
    )
    if intake_stage is not None:
        options = intake_stage.getElementsByTagName("options")[0]
        if not any(option.getAttribute("value") == "918510007" for option in descendants(options, "option")):
            fragment = minidom.parseString(
                """<option value="918510007" ExternalValue="" IsHidden="0"><labels><label description="Resubmit OCR" languagecode="1033"/></labels><Descriptions><Description description="" languagecode="1033"/></Descriptions></option>"""
            ).documentElement
            options.appendChild(doc.importNode(fragment, True))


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


def secure_action_data(action: dict) -> None:
    unsupported = {
        "AppendToArrayVariable", "AppendToStringVariable", "DecrementVariable",
        "Foreach", "If", "IncrementVariable", "InitializeVariable", "Recurrence",
        "Scope", "SetVariable", "Switch", "Terminate", "Until",
    }
    if action["type"] in unsupported:
        runtime = action.get("runtimeConfiguration")
        if runtime is not None:
            runtime.pop("secureData", None)
            if not runtime:
                action.pop("runtimeConfiguration")
        return
    if isinstance(action.get("inputs"), (dict, str)):
        # These built-ins secure outputs through Secure Inputs, not an outputs flag.
        inputs_only = action["type"] in {"Compose", "ParseJson", "Response", "Wait"}
        action.setdefault("runtimeConfiguration", {})["secureData"] = {
            "properties": ["inputs"] if inputs_only else ["inputs", "outputs"]
        }


def xml_bytes(doc: minidom.Document) -> bytes:
    # minidom preserves prefixes used inside XAML type/expression strings.
    node = doc if doc.version else doc.documentElement
    return node.toxml(encoding="utf-8") + b"\n"


def add_connection(doc: minidom.Document, logical: str, display: str) -> None:
    parent = descendants(doc, "connectionreferences")[0]
    ref = doc.createElement("connectionreference")
    ref.setAttribute("connectionreferencelogicalname", logical)
    for tag, value in (
        ("connectionreferencedisplayname", display),
        ("connectorid", "/providers/Microsoft.PowerApps/apis/shared_webcontentsv2"),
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
    classifier = actions["HTTP_Classify"]
    actions["HTTP_Classify"] = {
        "type": classifier["type"],
        "inputs": blueprint["classifier"]["invoke_action"]["inputs"],
        "runAfter": classifier.get("runAfter", {}),
        **{key: value for key, value in classifier.items() if key not in {"type", "inputs", "runAfter"}},
    }
    actions["Validate_classifier_response"] = {
        "type": "ParseJson",
        "inputs": {
            "content": blueprint["classifier"]["normalize_response"],
            "schema": blueprint["success_response_schema"],
        },
        "runAfter": {"HTTP_Classify": ["Succeeded"]},
    }
    actions.pop("Filter_classifier_messages", None)
    actions.pop("Filter_classifier_text", None)
    actions["Parse_classification"]["inputs"]["content"] = blueprint["classifier"]["parse_classification_output"]
    actions["Parse_classification"]["runAfter"] = {"Validate_classifier_response": ["Succeeded"]}
    if "Create_intake" in actions:
        parameters = actions["Create_intake"].setdefault("inputs", {}).setdefault("parameters", {})
        parameters["item/qih_ocrtargettemplate"] = 918510100
    flow["properties"]["connectionReferences"].pop("shared_webcontents_classifier", None)
    flow["properties"]["connectionReferences"]["shared_webcontents_api"] = {
        "runtimeSource": "embedded",
        "connection": {"connectionReferenceLogicalName": "qih_http_api"},
        "api": {"name": "shared_webcontentsv2"},
    }

    def replace_in_scope(siblings: dict) -> None:
        if "HTTP_OCR" in siblings:
            parser = siblings["HTTP_OCR"]
            compose_request = json.loads(json.dumps(blueprint["structured_ocr"]["request_compose"]))
            compose_request["runAfter"] = {"Compose_target_schema": ["Succeeded"]}
            invoke = json.loads(json.dumps(blueprint["structured_ocr"]["invoke_action"]))
            invoke["runAfter"] = {"Compose_structured_ocr_request": ["Succeeded"]}
            siblings["Compose_structured_ocr_request"] = compose_request
            siblings["Invoke_structured_OCR"] = invoke
            parser["inputs"]["content"] = blueprint["structured_ocr"]["normalize_existing_HTTP_OCR_ParseJson_content"]
            parser["inputs"]["schema"] = blueprint["success_response_schema"]
            parser["runAfter"] = {"Invoke_structured_OCR": ["Succeeded"]}
        for action in list(siblings.values()):
            replace_in_scope(action.get("actions", {}))
            replace_in_scope(action.get("else", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                replace_in_scope(case.get("actions", {}))
            replace_in_scope(action.get("default", {}).get("actions", {}))

    replace_in_scope(actions)
    def require_all_item_confidence(siblings: dict) -> None:
        if "Is_high_confidence" in siblings:
            siblings["Filter_low_confidence_items"] = {
                "type": "Query",
                "inputs": {
                    "from": "@body('Parse_extraction')?['items']",
                    "where": (
                        "@less(float(coalesce(item()?['confidence'], 0)), "
                        "float(parameters('Confidence Threshold (qih_ConfidenceThreshold)')))"
                    ),
                },
                "runAfter": {"Apply_to_each": ["Succeeded"]},
            }
            condition = siblings["Is_high_confidence"]
            condition["runAfter"] = {"Filter_low_confidence_items": ["Succeeded"]}
            expression = condition["expression"]["equals"][0]
            if "Filter_low_confidence_items" not in expression:
                expression = expression.removesuffix(")") + (
                    ",equals(length(body('Filter_low_confidence_items')),0))"
                )
                condition["expression"]["equals"][0] = expression
        for name, action in list(siblings.items()):
            if name == "Create_schedule_item":
                action["inputs"]["parameters"]["item/qih_lowconfidence"] = (
                    "@less(float(coalesce(items('Apply_to_each')?['confidence'], 0)), "
                    "float(parameters('Confidence Threshold (qih_ConfidenceThreshold)')))"
                )
            require_all_item_confidence(action.get("actions", {}))
            require_all_item_confidence(action.get("else", {}).get("actions", {}))
            for case in action.get("cases", {}).values():
                require_all_item_confidence(case.get("actions", {}))
            require_all_item_confidence(action.get("default", {}).get("actions", {}))

    require_all_item_confidence(actions)
    for _, action in walk_actions(actions):
        secure_action_data(action)
    if GUARD in actions:
        actions[GUARD] = actions.pop(GUARD)


def wire_shared_mailbox(flow: dict) -> None:
    definition = flow["properties"]["definition"]
    actions = definition["actions"]
    if "HTTP_Classify" not in actions:
        return
    parameter = "Quotes Mailbox (qih_QuotesMailbox)"
    definition["parameters"][parameter] = {
        "type": "String",
        "defaultValue": "",
        "metadata": {
            "schemaName": "qih_QuotesMailbox",
            "description": "Primary address of the receiving shared queue mailbox.",
        },
    }
    for trigger in definition["triggers"].values():
        inputs = trigger.get("inputs", {})
        parameters = inputs.get("parameters", {})
        if parameters.get("subscriptionRequest/entityname") == "email":
            parameters["subscriptionRequest/filterexpression"] = (
                "@concat('directioncode eq false and contains(torecipients,''', "
                f"parameters('{parameter}'), ''')')"
            )


def wire_quote_actions(flow: dict) -> None:
    definition = flow["properties"]["definition"]
    actions = definition["actions"]
    if "Compose_premium" not in actions:
        return
    blueprint = json.loads((ROOT / "blueprints/http-actions.json").read_bytes())
    canonical_schema = json.loads(
        (ROOT.parent / "schemas" / "motor-fleet-schedule.json").read_bytes()
    )
    extraction_schema = deepcopy(canonical_schema)
    extraction_schema["properties"]["document_type"] = {
        "type": ["string", "null"],
        "enum": [
            "motor_fleet_schedule",
            "commercial_property_schedule",
            "personal_lines_schedule",
        ],
    }
    list_items = deepcopy(actions["List_items"])
    list_items["runAfter"] = {}
    parse_reviewed = {
        "type": "ParseJson",
        "inputs": {
            "content": "@coalesce(triggerOutputs()?['body/qih_extractedjson'], '{}')",
            "schema": extraction_schema,
        },
        "runAfter": {"List_items": ["Succeeded"]},
    }
    select_items = {
        "type": "Select",
        "inputs": {
            "from": "@outputs('List_items')?['body/value']",
            "select": {
                "item_number": "@item()?['qih_itemnumber']",
                "description": "@item()?['qih_name']",
                "make_model": "@item()?['qih_makemodel']",
                "year": "@item()?['qih_year']",
                "registration_or_identifier": "@item()?['qih_registrationidentifier']",
                "vin_or_serial": "@item()?['qih_vinserial']",
                "sum_insured": "@item()?['qih_suminsuredzar']",
            },
        },
        "runAfter": {"Parse_reviewed_extraction": ["Succeeded"]},
    }
    compose = {
        "type": "Compose",
        "inputs": {
            "quote_reference": "@triggerOutputs()?['body/qih_name']",
            "insured_name": "@coalesce(triggerOutputs()?['body/qih_insuredname'], body('Parse_reviewed_extraction')?['insured_name'])",
            "requested_inception_date": "@if(empty(coalesce(triggerOutputs()?['body/qih_inceptiondate'], body('Parse_reviewed_extraction')?['requested_inception_date'])), null, formatDateTime(coalesce(triggerOutputs()?['body/qih_inceptiondate'], body('Parse_reviewed_extraction')?['requested_inception_date']), 'yyyy-MM-dd'))",
            "currency": "@coalesce(body('Parse_reviewed_extraction')?['currency'], 'ZAR')",
            "items": "@body('Select_quote_items')",
        },
        "runAfter": {"Select_quote_items": ["Succeeded"]},
    }
    invoke = deepcopy(blueprint["quote"]["invoke_action"])
    invoke["runAfter"] = {"Compose_quote_request": ["Succeeded"]}
    validate = {
        "type": "ParseJson",
        "inputs": {
            "content": blueprint["quote"]["normalize_response"],
            "schema": blueprint["quote"]["success_response_schema"],
        },
        "runAfter": {"HTTP_Quote": ["Succeeded"]},
    }
    update = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "UpdateOnlyRecord",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "qih_quoteintakes",
                "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                "item/qih_draftresponse": "@body('Validate_quote_response')?['data']?['draft_response']",
                "item/qih_totalsuminsuredzar": "@body('Validate_quote_response')?['data']?['total_sum_insured']",
                "item/qih_indicativepremium": "@body('Validate_quote_response')?['data']?['indicative_premium']",
                "item/qih_intakestage": 918510003,
                "item/qih_reviewreason": "Mock quote generated; CSR review and explicit approval required before send.",
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {"Validate_quote_response": ["Succeeded"]},
    }
    scope = {
        "type": "Scope",
        "actions": {
            "List_items": list_items,
            "Parse_reviewed_extraction": parse_reviewed,
            "Select_quote_items": select_items,
            "Compose_quote_request": compose,
            "HTTP_Quote": invoke,
            "Validate_quote_response": validate,
            "Update_intake_quote": update,
        },
        "runAfter": {},
    }
    failed = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "UpdateOnlyRecord",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "qih_quoteintakes",
                "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                "item/qih_intakestage": 918510001,
                "item/qih_reviewreason": "Mock quote request failed; review the extracted JSON and schedule items, then submit again.",
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {"Scope_quote_api": ["Failed", "TimedOut"]},
    }
    definition["actions"] = {
        "Scope_quote_api": scope,
        "Mark_quote_failed": failed,
    }
    flow["properties"]["connectionReferences"]["shared_webcontents_api"] = {
        "runtimeSource": "embedded",
        "connection": {"connectionReferenceLogicalName": "qih_http_api"},
        "api": {"name": "shared_webcontentsv2"},
    }
    for _, action in walk_actions(definition["actions"]):
        secure_action_data(action)

    templates = json.loads((ROOT / "blueprints/schedule-templates.json").read_bytes())
    definition["parameters"]["Confidence Threshold (qih_ConfidenceThreshold)"] = {
        "type": "Float",
        "defaultValue": 0.85,
        "metadata": {
            "schemaName": "qih_ConfidenceThreshold",
            "description": "Receiving-environment configuration.",
        },
    }
    definition["parameters"]["Motor Fleet Schedule Schema (qih_MotorFleetScheduleSchema)"] = {
        "type": "String",
        "defaultValue": json.dumps(canonical_schema, separators=(",", ":")),
        "metadata": {
            "schemaName": "qih_MotorFleetScheduleSchema",
            "description": "Receiving-environment configuration.",
        },
    }
    commercial = json.dumps(
        templates["commercial-property-schedule"]["schema"], separators=(",", ":")
    )
    personal = json.dumps(
        templates["personal-lines-schedule"]["schema"], separators=(",", ":")
    )
    schema_expression = (
        "@if(equals(triggerOutputs()?['body/qih_ocrtargettemplate'], 918510101), "
        f"json('{commercial}'), if(equals(triggerOutputs()?['body/qih_ocrtargettemplate'], 918510102), "
        f"json('{personal}'), json(parameters('Motor Fleet Schedule Schema "
        "(qih_MotorFleetScheduleSchema)'))))"
    )
    key_expression = (
        "@if(equals(triggerOutputs()?['body/qih_ocrtargettemplate'], 918510101), "
        "'commercial-property-schedule', if(equals(triggerOutputs()?['body/qih_ocrtargettemplate'], "
        "918510102), 'personal-lines-schedule', 'motor-fleet-schedule'))"
    )
    list_email = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "ListRecords",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "emails",
                "$filter": "@concat('_regardingobjectid_value eq ', triggerOutputs()?['body/qih_quoteintakeid'])",
                "$orderby": "createdon asc",
                "$top": 1,
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {},
    }
    list_attachments = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "ListRecords",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "activitymimeattachments",
                "fetchXml": (
                    "<fetch top=\"50\"><entity name=\"activitymimeattachment\">"
                    "<attribute name=\"filename\"/><attribute name=\"mimetype\"/>"
                    "<attribute name=\"filesize\"/><attribute name=\"body\"/>"
                    "<filter><condition attribute=\"objectid\" operator=\"eq\" "
                    "value=\"@{first(outputs('List_source_email')?['body/value'])?['activityid']}\"/>"
                    "</filter></entity></fetch>"
                ),
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {"List_source_email": ["Succeeded"]},
    }
    filter_attachment = {
        "type": "Query",
        "inputs": {
            "from": "@outputs('List_resubmit_attachments')?['body/value']",
            "where": "@or(contains(toLower(item()?['mimetype']), 'pdf'), and(contains(toLower(item()?['mimetype']), 'image'), greater(item()?['filesize'], 50000)))",
        },
        "runAfter": {"List_resubmit_attachments": ["Succeeded"]},
    }
    compose_schema = {
        "type": "Compose",
        "inputs": schema_expression,
        "runAfter": {"Filter_resubmit_attachments": ["Succeeded"]},
    }
    compose_request = {
        "type": "Compose",
        "inputs": {
            "document_base64": "@first(body('Filter_resubmit_attachments'))?['body']",
            "filename": "@first(body('Filter_resubmit_attachments'))?['filename']",
            "schema": "@outputs('Compose_resubmit_schema')",
        },
        "runAfter": {
            "Compose_resubmit_schema": ["Succeeded"],
            "Compose_resubmit_template_key": ["Succeeded"],
        },
    }
    invoke_ocr = deepcopy(blueprint["structured_ocr"]["invoke_action"])
    invoke_ocr["inputs"]["parameters"]["request/body"] = (
        "@string(outputs('Compose_resubmit_ocr_request'))"
    )
    invoke_ocr["runAfter"] = {"Compose_resubmit_ocr_request": ["Succeeded"]}
    validate_ocr = {
        "type": "ParseJson",
        "inputs": {
            "content": "@json(string(body('Invoke_resubmit_OCR')))",
            "schema": blueprint["success_response_schema"],
        },
        "runAfter": {"Invoke_resubmit_OCR": ["Succeeded"]},
    }
    parse_extraction = {
        "type": "ParseJson",
        "inputs": {
            "content": "@body('Validate_resubmit_OCR')?['data']",
            "schema": extraction_schema,
        },
        "runAfter": {"Validate_resubmit_OCR": ["Succeeded"]},
    }
    list_existing = deepcopy(list_items)
    list_existing["runAfter"] = {"Parse_resubmitted_extraction": ["Succeeded"]}
    delete_existing = {
        "type": "Foreach",
        "foreach": "@outputs('List_existing_items')?['body/value']",
        "actions": {
            "Delete_existing_schedule_item": {
                "type": "OpenApiConnection",
                "inputs": {
                    "host": {
                        "connectionName": "shared_commondataserviceforapps",
                        "operationId": "DeleteRecord",
                        "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
                    },
                    "parameters": {
                        "entityName": "qih_scheduleitems",
                        "recordId": "@items('Delete_existing_items')?['qih_scheduleitemid']",
                    },
                    "authentication": "@parameters('$authentication')",
                },
            }
        },
        "runAfter": {"List_existing_items": ["Succeeded"]},
    }
    update_extraction = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "UpdateOnlyRecord",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "qih_quoteintakes",
                "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                "item/qih_targetschemakey": key_expression,
                "item/qih_targetschemaversion": "1",
                "item/qih_insuredname": "@body('Parse_resubmitted_extraction')?['insured_name']",
                "item/qih_inceptiondate": "@if(empty(body('Parse_resubmitted_extraction')?['requested_inception_date']), null, body('Parse_resubmitted_extraction')?['requested_inception_date'])",
                "item/qih_totalsuminsuredzar": "@body('Parse_resubmitted_extraction')?['total_sum_insured']",
                "item/qih_extractionconfidence": "@body('Parse_resubmitted_extraction')?['overall_confidence']",
                "item/qih_extractedmarkdown": "@body('Parse_resubmitted_extraction')?['markdown']",
                "item/qih_extractedjson": "@body('Validate_resubmit_OCR')?['formatted_data']",
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {"Delete_existing_items": ["Succeeded"]},
    }
    create_items = {
        "type": "Foreach",
        "foreach": "@body('Parse_resubmitted_extraction')?['items']",
        "actions": {
            "Create_resubmitted_schedule_item": {
                "type": "OpenApiConnection",
                "inputs": {
                    "host": {
                        "connectionName": "shared_commondataserviceforapps",
                        "operationId": "CreateRecord",
                        "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
                    },
                    "parameters": {
                        "entityName": "qih_scheduleitems",
                        "item/qih_name": "@items('Create_resubmitted_items')?['description']",
                        "item/qih_itemnumber": "@items('Create_resubmitted_items')?['item_number']",
                        "item/qih_makemodel": "@items('Create_resubmitted_items')?['make_model']",
                        "item/qih_year": "@items('Create_resubmitted_items')?['year']",
                        "item/qih_registrationidentifier": "@items('Create_resubmitted_items')?['registration_or_identifier']",
                        "item/qih_vinserial": "@items('Create_resubmitted_items')?['vin_or_serial']",
                        "item/qih_riskaddress": "@items('Create_resubmitted_items')?['risk_address']",
                        "item/qih_use": "@items('Create_resubmitted_items')?['use']",
                        "item/qih_suminsuredzar": "@items('Create_resubmitted_items')?['sum_insured']",
                        "item/qih_itemconfidence": "@items('Create_resubmitted_items')?['confidence']",
                        "item/qih_lowconfidence": (
                            "@less(float(coalesce(items('Create_resubmitted_items')?['confidence'], 0)), "
                            "float(parameters('Confidence Threshold (qih_ConfidenceThreshold)')))"
                        ),
                        "item/qih_QuoteIntake@odata.bind": "qih_quoteintakes(@{triggerOutputs()?['body/qih_quoteintakeid']})",
                    },
                    "authentication": "@parameters('$authentication')",
                },
            }
        },
        "runAfter": {"Update_resubmitted_extraction": ["Succeeded"]},
    }
    filter_low = {
        "type": "Query",
        "inputs": {
            "from": "@body('Parse_resubmitted_extraction')?['items']",
            "where": (
                "@less(float(coalesce(item()?['confidence'], 0)), "
                "float(parameters('Confidence Threshold (qih_ConfidenceThreshold)')))"
            ),
        },
        "runAfter": {"Create_resubmitted_items": ["Succeeded"]},
    }
    route = {
        "type": "If",
        "expression": {
            "equals": [
                "@and(greaterOrEquals(float(coalesce(body('Parse_resubmitted_extraction')?['overall_confidence'], 0)), float(parameters('Confidence Threshold (qih_ConfidenceThreshold)'))),greater(length(coalesce(body('Parse_resubmitted_extraction')?['items'],json('[]'))),0),equals(length(body('Filter_resubmitted_low_confidence')),0),equals(length(coalesce(body('Parse_resubmitted_extraction')?['missing_or_unclear_fields'],json('[]'))),0))",
                True,
            ]
        },
        "runAfter": {"Filter_resubmitted_low_confidence": ["Succeeded"]},
        "actions": {
            "Mark_resubmitted_verified": {
                "type": "OpenApiConnection",
                "inputs": {
                    "host": {
                        "connectionName": "shared_commondataserviceforapps",
                        "operationId": "UpdateOnlyRecord",
                        "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
                    },
                    "parameters": {
                        "entityName": "qih_quoteintakes",
                        "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                        "item/qih_intakestage": 918510002,
                        "item/qih_reviewreason": "@concat('OCR resubmitted with template ', outputs('Compose_resubmit_template_key'), ' and passed configured confidence checks.')",
                    },
                    "authentication": "@parameters('$authentication')",
                },
            }
        },
        "else": {
            "actions": {
                "Mark_resubmitted_review": {
                    "type": "OpenApiConnection",
                    "inputs": {
                        "host": {
                            "connectionName": "shared_commondataserviceforapps",
                            "operationId": "UpdateOnlyRecord",
                            "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
                        },
                        "parameters": {
                            "entityName": "qih_quoteintakes",
                            "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                            "item/qih_intakestage": 918510001,
                            "item/qih_reviewreason": "@concat('OCR resubmitted with ', outputs('Compose_resubmit_template_key'), ' but remains below confidence or has unclear fields: ', join(body('Parse_resubmitted_extraction')?['missing_or_unclear_fields'], ', '))",
                        },
                        "authentication": "@parameters('$authentication')",
                    },
                }
            }
        },
    }
    resubmit_scope = {
        "type": "Scope",
        "actions": {
            "List_source_email": list_email,
            "List_resubmit_attachments": list_attachments,
            "Filter_resubmit_attachments": filter_attachment,
            "Compose_resubmit_schema": compose_schema,
            "Compose_resubmit_template_key": {"type": "Compose", "inputs": key_expression,
                                              "runAfter": {"Compose_resubmit_schema": ["Succeeded"]}},
            "Compose_resubmit_ocr_request": compose_request,
            "Invoke_resubmit_OCR": invoke_ocr,
            "Validate_resubmit_OCR": validate_ocr,
            "Parse_resubmitted_extraction": parse_extraction,
            "List_existing_items": list_existing,
            "Delete_existing_items": delete_existing,
            "Update_resubmitted_extraction": update_extraction,
            "Create_resubmitted_items": create_items,
            "Filter_resubmitted_low_confidence": filter_low,
            "Route_resubmitted_extraction": route,
        },
        "runAfter": {},
    }
    resubmit_failed = {
        "type": "OpenApiConnection",
        "inputs": {
            "host": {
                "connectionName": "shared_commondataserviceforapps",
                "operationId": "UpdateOnlyRecord",
                "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
            },
            "parameters": {
                "entityName": "qih_quoteintakes",
                "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                "item/qih_intakestage": 918510001,
                "item/qih_reviewreason": "OCR resubmission failed; review the template, original email attachment and extracted data, then try again.",
            },
            "authentication": "@parameters('$authentication')",
        },
        "runAfter": {"Scope_resubmit_ocr": ["Failed", "TimedOut"]},
    }
    resubmit_root = {
        "type": "If",
        "expression": {
            "equals": ["@triggerOutputs()?['body/qih_intakestage']", 918510007],
        },
        "runAfter": {},
        "actions": {
            "Scope_resubmit_ocr": resubmit_scope,
            "Mark_resubmit_failed": resubmit_failed,
        },
        "else": {
            "actions": {
                "Scope_quote_api": scope,
                "Mark_quote_failed": failed,
            }
        },
    }
    for trigger in definition["triggers"].values():
        trigger["inputs"]["parameters"]["subscriptionRequest/filterexpression"] = (
            "qih_intakestage eq 918510002 or qih_intakestage eq 918510007"
        )
    definition["actions"] = {"Route_quote_or_OCR_resubmit": resubmit_root}
    for _, action in walk_actions(definition["actions"]):
        secure_action_data(action)


def wire_send_actions(flow: dict) -> None:
    definition = flow["properties"]["definition"]
    actions = definition["actions"]
    if "Send_reply" not in actions:
        return
    parameter = "Quotes Mailbox (qih_QuotesMailbox)"
    definition["parameters"][parameter] = {
        "type": "String",
        "defaultValue": "",
        "metadata": {
            "schemaName": "qih_QuotesMailbox",
            "description": "Primary address of the approved shared outbound queue mailbox.",
        },
    }
    list_queue = deepcopy(actions["List_queue"])
    list_queue["runAfter"] = {}
    list_queue["inputs"]["parameters"]["$filter"] = (
        "@concat('emailaddress eq ''', replace("
        f"parameters('{parameter}'), '''', ''''''), '''')"
    )
    create_reply = deepcopy(actions["Create_reply"])
    create_reply["runAfter"] = {"List_queue": ["Succeeded"]}
    create_reply["inputs"]["parameters"]["item/subject"] = (
        "@concat('Indicative quote ', triggerOutputs()?['body/qih_name'], ' - ', "
        "triggerOutputs()?['body/qih_insuredname'])"
    )
    send_reply = deepcopy(actions["Send_reply"])
    send_reply["runAfter"] = {"Create_reply": ["Succeeded"]}
    update_sent = deepcopy(actions["Update_intake_sent"])
    update_sent["runAfter"] = {"Send_reply": ["Succeeded"]}
    ready = {
        "type": "If",
        "runAfter": {},
        "expression": {
            "equals": [
                "@and(not(empty(parameters('Quotes Mailbox (qih_QuotesMailbox)'))),"
                "not(empty(triggerOutputs()?['body/qih_draftresponse'])),"
                "not(empty(triggerOutputs()?['body/qih_brokeremail'])),"
                "greater(float(coalesce(triggerOutputs()?['body/qih_indicativepremium'], 0)), 0),"
                "empty(triggerOutputs()?['body/qih_quotesenton']))",
                True,
            ]
        },
        "actions": {
            "List_queue": list_queue,
            "Create_reply": create_reply,
            "Send_reply": send_reply,
            "Update_intake_sent": update_sent,
        },
        "else": {
            "actions": {
                "Reject_incomplete_send": {
                    "type": "OpenApiConnection",
                    "inputs": {
                        "host": {
                            "connectionName": "shared_commondataserviceforapps",
                            "operationId": "UpdateOnlyRecord",
                            "apiId": "/providers/Microsoft.PowerApps/apis/shared_commondataserviceforapps",
                        },
                        "parameters": {
                            "entityName": "qih_quoteintakes",
                            "recordId": "@triggerOutputs()?['body/qih_quoteintakeid']",
                            "item/qih_intakestage": 918510001,
                            "item/qih_reviewreason": "Send blocked: mailbox, draft, recipient, quote amount or prior-send state was invalid.",
                        },
                        "authentication": "@parameters('$authentication')",
                    },
                },
            }
        },
    }
    definition["actions"] = {
        "Is_send_ready": ready,
    }
    for _, action in walk_actions(definition["actions"]):
        secure_action_data(action)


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
            # wire_http_actions supplies the protected API contract below.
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
                    "runAfter": {request_name: ["Succeeded"]},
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
            wire_shared_mailbox(flow)
            wire_quote_actions(flow)
            wire_send_actions(flow)
            used_parameters = set(re.findall(
                r"parameters\('([^']+)'\)",
                json.dumps({"actions": definition["actions"], "triggers": definition["triggers"]}),
            ))
            definition["parameters"] = {
                name: value for name, value in definition["parameters"].items()
                if not value.get("metadata", {}).get("schemaName") or name in used_parameters
            }
            for _, action in walk_actions(actions):
                secure_action_data(action)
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
                remove_nodes(publisher, ("Addresses",))
                names = descendants(doc, "SolutionManifest")[0]
                for node in names.childNodes:
                    if node.nodeType == Node.ELEMENT_NODE and node.nodeName in ("LocalizedNames", "Descriptions"):
                        for label in descendants(node, "LocalizedName") + descendants(node, "Description"):
                            label.setAttribute("description", "AI Quote Intake Hub")
            elif name == "customizations.xml":
                add_ocr_resubmit_metadata(doc)
                add_review_form_section(doc)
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
