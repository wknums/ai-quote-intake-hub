"""Offline tests: no tenant access, network calls, real mail or third-party packages."""

from __future__ import annotations

import importlib.util
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "power-platform"
SOURCE = PACKAGE / "source"
SPEC = importlib.util.spec_from_file_location("quote_solution_packaging", PACKAGE / "scripts/package_solution.py")
assert SPEC is not None and SPEC.loader is not None
PACKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKER)


def all_values(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from all_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from all_values(child)
    else:
        yield value


class PowerPlatformSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.custom = ET.parse(SOURCE / "customizations.xml").getroot()
        cls.solution = ET.parse(SOURCE / "solution.xml").getroot()
        cls.flows = [json.loads(p.read_bytes()) for p in sorted((SOURCE / "Workflows").glob("*.json"))]
        cls.env = {
            ET.parse(p).getroot().attrib["schemaname"]: ET.parse(p).getroot()
            for p in (SOURCE / "environmentvariabledefinitions").rglob("*.xml")
        }

    def test_every_source_member_is_parseable_and_expected(self):
        files = [p for p in SOURCE.rglob("*") if p.is_file()]
        self.assertEqual(len(files), 16)
        for file in files:
            with self.subTest(member=file.relative_to(SOURCE).as_posix()):
                self.assertIn(file.suffix, (".xml", ".xaml", ".json"))
                if file.suffix == ".json":
                    json.loads(file.read_bytes())
                else:
                    ET.fromstring(file.read_bytes())
        json.loads((PACKAGE / "blueprints/http-actions.json").read_bytes())
        json.loads((PACKAGE / "schemas/motor-fleet-schedule.schema.json").read_bytes())

    def test_component_inventory_is_honest(self):
        entities = self.custom.findall("Entities/Entity")
        self.assertEqual(len(entities), 3)
        self.assertEqual(sum(len(e.findall(".//systemform")) for e in entities), 8)
        self.assertEqual(sum(len(e.findall(".//savedquery")) for e in entities), 26)
        self.assertEqual(len(self.custom.findall("EntityRelationships/EntityRelationship")), 19)
        self.assertEqual(len(self.flows), 3)
        self.assertEqual(len(self.custom.findall("AppModules/AppModule")), 1)
        self.assertEqual(len(self.custom.findall("AppModuleSiteMaps/AppModuleSiteMap")), 1)
        self.assertFalse(self.custom.findall(".//CanvasApp"))
        self.assertFalse(self.custom.findall("Roles/Role"))
        self.assertEqual(self.custom.findtext("AppModules/AppModule/UniqueName"), "qih_QuoteIntakeHub")
        self.assertEqual(self.solution.findtext("SolutionManifest/Managed"), "0")

    def test_workflows_are_off_and_cloud_roots_are_fail_closed(self):
        workflows = self.custom.findall("Workflows/Workflow")
        self.assertEqual(len(workflows), 4)
        for workflow in workflows:
            self.assertEqual(workflow.findtext("StateCode"), "0")
            self.assertEqual(workflow.findtext("StatusCode"), "1")
        for flow in self.flows:
            actions = flow["properties"]["definition"]["actions"]
            guard = actions[PACKER.GUARD]
            self.assertEqual(guard["type"], "Terminate")
            self.assertEqual(guard["inputs"]["runStatus"], "Failed")
            roots = [(n, a) for n, a in actions.items() if not a.get("runAfter")]
            self.assertEqual([n for n, _ in roots], [PACKER.GUARD])
            self.assertTrue(any(PACKER.GUARD in a.get("runAfter", {}) for a in actions.values()))

    def test_no_legacy_auth_actions_or_credential_variables(self):
        credential = re.compile(r"(client.?secret|api.?key|ocrkey|mctenantid|mcclientid|foundryaudience)", re.I)
        self.assertFalse(any(credential.search(name) for name in self.env))
        for flow in self.flows:
            definition = flow["properties"]["definition"]
            self.assertFalse(any(credential.search(name) for name in definition["parameters"]))
            for _, action in PACKER.walk_actions(definition["actions"]):
                self.assertNotEqual(action["type"], "Http")
                inputs = action.get("inputs", {})
                if not isinstance(inputs, dict):
                    continue
                self.assertFalse(isinstance(inputs.get("authentication"), dict))
                parameters = inputs.get("parameters", {})
                headers = inputs.get("headers", parameters.get("request/headers", parameters.get("headers", {})))
                self.assertFalse(any(k.lower() in ("authorization", "api-key", "x-api-key") for k in headers))
        self.assertFalse(self.custom.findall(".//AppModuleRoleMaps"))

    def test_deployment_defaults_are_empty_and_no_values_exported(self):
        allowed = {"qih_DemoRatePercent", "qih_ConfidenceThreshold", "qih_MotorFleetScheduleSchema"}
        self.assertEqual(len(self.env), 8)
        for name, env in self.env.items():
            self.assertFalse(env.findall(".//environmentvariablevalue"))
            if name not in allowed:
                self.assertFalse(env.findtext("defaultvalue"))
        for flow in self.flows:
            definition = flow["properties"]["definition"]
            used_parameters = {
                name for value in all_values({"actions": definition["actions"], "triggers": definition["triggers"]})
                if isinstance(value, str) for name in re.findall(r"parameters\('([^']+)'\)", value)
            }
            for parameter_name, parameter in definition["parameters"].items():
                name = parameter.get("metadata", {}).get("schemaName")
                if name and name not in allowed:
                    self.assertFalse(parameter.get("defaultValue"))
                if name:
                    self.assertIn(name, self.env)
                    self.assertIn(parameter_name, used_parameters, "Do not bind unused blank environment values")
            for trigger in flow["properties"]["definition"]["triggers"].values():
                self.assertNotIn("subscriptionRequest/name", trigger.get("inputs", {}).get("parameters", {}))
        publisher = self.solution.find("SolutionManifest/Publisher")
        self.assertEqual(publisher.findtext("CustomizationPrefix"), "qih")
        for tag in ("EMailAddress", "SupportingWebsiteUrl"):
            self.assertFalse(publisher.findtext(tag))
        self.assertFalse(publisher.findall("Addresses"), "Omit private addresses rather than blanking required numeric fields")

    def test_connection_reference_closure(self):
        refs = {
            r.attrib["connectionreferencelogicalname"]: r.findtext("connectorid")
            for r in self.custom.findall("connectionreferences/connectionreference")
        }
        self.assertEqual(len(refs), 5)
        self.assertTrue(refs["qih_http_api"].endswith("/shared_webcontentsv2"))
        self.assertEqual(refs["qih_http_classifier"], refs["qih_http_api"])
        for flow in self.flows:
            references = flow["properties"]["connectionReferences"]
            for ref in references.values():
                logical = ref["connection"]["connectionReferenceLogicalName"]
                self.assertIn(logical, refs)
                self.assertEqual(refs[logical].split("/")[-1], ref["api"]["name"])
                self.assertEqual(set(ref["connection"]), {"connectionReferenceLogicalName"})
            definition = flow["properties"]["definition"]
            all_actions = list(PACKER.walk_actions(definition["actions"])) + list(definition["triggers"].items())
            for _, action in all_actions:
                inputs = action.get("inputs", {})
                if not isinstance(inputs, dict) or "host" not in inputs:
                    continue
                host = inputs["host"]
                self.assertIn(host["connectionName"], references)
                api = references[host["connectionName"]]["api"]["name"]
                self.assertTrue(host["apiId"].endswith("/" + api))

    def test_component_and_file_reference_closure(self):
        names = {e.findtext("Name").lower() for e in self.custom.findall("Entities/Entity")}
        workflow_ids = {w.attrib["WorkflowId"].lower() for w in self.custom.findall("Workflows/Workflow")}
        for component in self.solution.findall(".//RootComponent"):
            kind = component.attrib["type"]
            if kind == "1":
                self.assertIn(component.attrib["schemaName"].lower(), names)
            elif kind == "29":
                self.assertIn(component.attrib["id"].lower(), workflow_ids)
            elif kind in ("62", "80"):
                self.assertEqual(component.attrib["schemaName"], "qih_QuoteIntakeHub")
        for node in self.custom.iter():
            if node.tag in ("JsonFileName", "XamlFileName", "FormulaDefinitionFileName"):
                self.assertTrue((SOURCE / node.text.lstrip("/")).is_file())
            if node.tag in ("ReferencingEntityName", "ReferencedEntityName", "PrimaryEntity"):
                if node.text and node.text.lower().startswith("qih_"):
                    self.assertIn(node.text.lower(), names)
        actual = {p.relative_to(SOURCE).as_posix() for p in (SOURCE / "Workflows").iterdir()}
        referenced = {n.text.lstrip("/") for w in self.custom.findall("Workflows/Workflow")
                      for n in w if n.tag in ("JsonFileName", "XamlFileName")}
        self.assertEqual(actual, referenced)
        sitemap = self.custom.find("AppModuleSiteMaps/AppModuleSiteMap")
        self.assertEqual(sitemap.findtext("SiteMapUniqueName"), "qih_QuoteIntakeHub")
        for subarea in sitemap.findall(".//SubArea"):
            self.assertIn(subarea.attrib["Entity"].lower(), names)

    def test_flow_dataverse_field_and_entity_sets_exist(self):
        entities = self.custom.findall("Entities/Entity")
        sets = {
            e.findtext(".//EntitySetName").lower(): {
                a.findtext("LogicalName").lower()
                for a in e.findall("EntityInfo/entity/attributes/attribute") if a.findtext("LogicalName")
            } for e in entities
        }
        for flow in self.flows:
            actions = flow["properties"]["definition"]["actions"]
            for _, action in PACKER.walk_actions(actions):
                inputs = action.get("inputs", {})
                if not isinstance(inputs, dict):
                    continue
                parameters = inputs.get("parameters", {})
                entity = parameters.get("entityName", "")
                if entity.startswith("qih_"):
                    self.assertIn(entity, sets)
                    for field in parameters:
                        if field.startswith("item/qih_"):
                            logical = field.split("/", 1)[1].split("@", 1)[0].lower()
                            self.assertIn(logical, sets[entity])

    def test_run_after_and_action_expression_reference_closure(self):
        def verify_siblings(actions):
            for action in actions.values():
                self.assertTrue(set(action.get("runAfter", {})).issubset(actions))
                verify_siblings(action.get("actions", {}))
                verify_siblings(action.get("else", {}).get("actions", {}))
                for case in action.get("cases", {}).values():
                    verify_siblings(case.get("actions", {}))
                verify_siblings(action.get("default", {}).get("actions", {}))

        for flow in self.flows:
            definition = flow["properties"]["definition"]
            verify_siblings(definition["actions"])
            names = {name for name, _ in PACKER.walk_actions(definition["actions"])}
            for _, action in PACKER.walk_actions(definition["actions"]):
                self.assertTrue(set(action.get("runAfter", {})).issubset(names))
            for value in all_values(definition):
                if isinstance(value, str):
                    for name in re.findall(r"(?:body|outputs|actions|items)\('([^']+)'\)", value):
                        self.assertIn(name, names)
                    for name in re.findall(r"parameters\('([^']+)'\)", value):
                        self.assertIn(name, definition["parameters"])

    def test_structured_json_adapter_and_classifier_are_wired(self):
        intake = next(f for f in self.flows if "HTTP_Classify" in f["properties"]["definition"]["actions"])
        actions = intake["properties"]["definition"]["actions"]
        classifier = actions["HTTP_Classify"]
        self.assertEqual(classifier["inputs"]["host"]["operationId"], "InvokeHttp")
        self.assertEqual(classifier["inputs"]["host"]["connectionName"], "shared_webcontents_api")
        self.assertEqual(classifier["inputs"]["parameters"]["request/url"], "/tools/classify")
        self.assertEqual(classifier["inputs"]["parameters"]["request/method"], "POST")
        self.assertNotIn("method", classifier["inputs"]["parameters"])
        self.assertEqual(actions["Compose_classifier_request"]["inputs"], {
            "email_text": "@outputs('Compose_user_prompt')",
        })
        self.assertEqual(actions["Parse_classification"]["inputs"]["content"], "@body('Validate_classifier_response')?['data']")
        self.assertEqual(actions["Parse_classification"]["runAfter"], {"Validate_classifier_response": ["Succeeded"]})
        self.assertEqual(actions["Validate_classifier_response"]["runAfter"], {"HTTP_Classify": ["Succeeded"]})
        self.assertEqual(actions["Validate_classifier_response"]["inputs"]["content"], "@json(string(body('HTTP_Classify')))")
        self.assertNotIn("shared_webcontents_classifier", intake["properties"]["connectionReferences"])
        self.assertTrue(classifier["inputs"]["parameters"]["request/body"].startswith("@string("))
        ocr = dict(PACKER.walk_actions(actions))["HTTP_OCR"]
        self.assertEqual(ocr["type"], "ParseJson")
        self.assertEqual(ocr["inputs"]["content"], "@json(string(body('Invoke_structured_OCR')))")
        all_actions = dict(PACKER.walk_actions(actions))
        invoke = all_actions["Invoke_structured_OCR"]
        self.assertEqual(invoke["inputs"]["host"]["connectionName"], "shared_webcontents_api")
        self.assertEqual(invoke["inputs"]["parameters"]["request/url"], "/tools/ocr_json")
        self.assertEqual(ocr["runAfter"], {"Invoke_structured_OCR": ["Succeeded"]})
        self.assertEqual(invoke["runAfter"], {"Compose_structured_ocr_request": ["Succeeded"]})
        compose = all_actions["Compose_structured_ocr_request"]
        self.assertEqual(compose["runAfter"], {"Compose_target_schema": ["Succeeded"]})
        self.assertEqual(compose["inputs"]["document_base64"], "@first(body('Filter_schedule_attachments'))?['body']")
        blueprint = json.loads((PACKAGE / "blueprints/http-actions.json").read_bytes())
        for action in (classifier, invoke, blueprint["ocr_text"]["invoke_action"]):
            self.assertEqual(action["inputs"]["parameters"]["request/headers"],
                             {"Content-Type": "application/json", "Accept": "text/plain"})
        self.assertEqual(actions["Validate_classifier_response"]["inputs"]["schema"], blueprint["success_response_schema"])
        self.assertEqual(ocr["inputs"]["schema"], blueprint["success_response_schema"])
        self.assertEqual(blueprint["classifier"]["classification_schema"],
                         json.loads((ROOT / "schemas/email-classification.json").read_bytes()))
        structured = blueprint["structured_ocr"]
        self.assertTrue(structured["automated_rewrite_supported"])
        wrapper = structured["required_backend_extension"]
        self.assertEqual(wrapper["path"], "/tools/ocr_json")
        self.assertEqual(set(wrapper["request_schema"]["required"]), {"document_base64", "filename", "schema"})

    def test_quote_generation_calls_protected_mock_api_and_returns_to_review(self):
        quote_flow = next(
            f for f in self.flows
            if "Route_quote_or_OCR_resubmit" in f["properties"]["definition"]["actions"]
        )
        actions = dict(PACKER.walk_actions(quote_flow["properties"]["definition"]["actions"]))
        route = quote_flow["properties"]["definition"]["actions"]["Route_quote_or_OCR_resubmit"]
        scope = route["else"]["actions"]["Scope_quote_api"]
        self.assertEqual(route["runAfter"], {PACKER.GUARD: ["Succeeded"]})
        self.assertNotIn("Compose_premium", actions)
        http = actions["HTTP_Quote"]
        self.assertEqual(http["inputs"]["host"]["operationId"], "InvokeHttp")
        self.assertEqual(http["inputs"]["parameters"]["request/url"], "/tools/quote")
        self.assertEqual(http["inputs"]["parameters"]["request/headers"],
                         {"Content-Type": "application/json", "Accept": "text/plain"})
        self.assertEqual(actions["Validate_quote_response"]["inputs"]["content"],
                         "@json(string(body('HTTP_Quote')))")
        update = actions["Update_intake_quote"]
        self.assertEqual(update["inputs"]["parameters"]["item/qih_intakestage"], 918510003)
        self.assertEqual(update["inputs"]["parameters"]["item/qih_indicativepremium"],
                         "@body('Validate_quote_response')?['data']?['indicative_premium']")
        failure = actions["Mark_quote_failed"]
        self.assertEqual(failure["inputs"]["parameters"]["item/qih_intakestage"], 918510001)
        refs = quote_flow["properties"]["connectionReferences"]
        self.assertEqual(refs["shared_webcontents_api"]["api"]["name"], "shared_webcontentsv2")

    def test_shared_mailbox_bindings_and_send_gate_are_complete(self):
        intake = next(f for f in self.flows if "HTTP_Classify" in f["properties"]["definition"]["actions"])
        send = next(f for f in self.flows if "Is_send_ready" in f["properties"]["definition"]["actions"])
        intake_definition = intake["properties"]["definition"]
        send_definition = send["properties"]["definition"]
        mailbox = "Quotes Mailbox (qih_QuotesMailbox)"
        self.assertIn(mailbox, intake_definition["parameters"])
        self.assertIn(mailbox, send_definition["parameters"])
        trigger_filter = next(iter(intake_definition["triggers"].values()))["inputs"]["parameters"][
            "subscriptionRequest/filterexpression"
        ]
        self.assertIn(f"parameters('{mailbox}')", trigger_filter)
        self.assertIn("contains(torecipients", trigger_filter)
        gate = send_definition["actions"]["Is_send_ready"]
        self.assertIn("not(empty(triggerOutputs()?['body/qih_draftresponse']))",
                      gate["expression"]["equals"][0])
        self.assertIn("empty(triggerOutputs()?['body/qih_quotesenton'])",
                      gate["expression"]["equals"][0])
        queue = dict(PACKER.walk_actions(gate["actions"]))["List_queue"]
        self.assertIn(f"parameters('{mailbox}')", queue["inputs"]["parameters"]["$filter"])
        self.assertEqual(gate["else"]["actions"]["Reject_incomplete_send"]["inputs"]["parameters"][
            "item/qih_intakestage"
        ], 918510001)
        actions = dict(PACKER.walk_actions(intake["properties"]["definition"]["actions"]))
        low_confidence = actions["Filter_low_confidence_items"]
        self.assertIn("qih_ConfidenceThreshold", low_confidence["inputs"]["where"])
        self.assertIn("length(body('Filter_low_confidence_items'))",
                      actions["Is_high_confidence"]["expression"]["equals"][0])
        self.assertIn("qih_ConfidenceThreshold",
                      actions["Create_schedule_item"]["inputs"]["parameters"]["item/qih_lowconfidence"])
        self.assertEqual(
            intake["properties"]["definition"]["actions"]["Create_intake"]["inputs"][
                "parameters"]["item/qih_ocrtargettemplate"
            ],
            918510100,
        )

    def test_csr_can_select_template_and_resubmit_ocr_from_original_email(self):
        quote_flow = next(
            f for f in self.flows
            if "Route_quote_or_OCR_resubmit" in f["properties"]["definition"]["actions"]
        )
        definition = quote_flow["properties"]["definition"]
        route = definition["actions"]["Route_quote_or_OCR_resubmit"]
        self.assertIn(918510007, route["expression"]["equals"])
        actions = dict(PACKER.walk_actions(route["actions"]))
        self.assertIn("List_source_email", actions)
        self.assertIn("List_resubmit_attachments", actions)
        self.assertIn("_regardingobjectid_value", json.dumps(actions["List_source_email"]))
        invoke = actions["Invoke_resubmit_OCR"]
        self.assertEqual(invoke["inputs"]["parameters"]["request/url"], "/tools/ocr_json")
        self.assertIn("commercial_property_schedule", json.dumps(actions["Compose_resubmit_schema"]))
        self.assertIn("personal_lines_schedule", json.dumps(actions["Compose_resubmit_schema"]))
        self.assertIn("Delete_existing_schedule_item", actions)
        self.assertIn("Create_resubmitted_schedule_item", actions)
        self.assertEqual(actions["Mark_resubmitted_verified"]["inputs"]["parameters"][
            "item/qih_intakestage"
        ], 918510002)
        self.assertEqual(actions["Mark_resubmitted_review"]["inputs"]["parameters"][
            "item/qih_intakestage"
        ], 918510001)
        controls = {
            node.attrib["datafieldname"]
            for node in self.custom.findall(".//control")
            if node.attrib.get("datafieldname")
        }
        self.assertIn("qih_ocrtargettemplate", controls)
        stage = next(
            attr for attr in self.custom.findall(".//attribute")
            if attr.findtext("LogicalName") == "qih_intakestage"
        )
        self.assertIn(
            "Resubmit OCR",
            [label.attrib["description"] for label in stage.findall(".//label")],
        )

    def test_review_form_exposes_editable_extraction_and_draft_fields(self):
        controls = {
            node.attrib["datafieldname"]
            for node in self.custom.findall(".//control")
            if node.attrib.get("datafieldname")
        }
        self.assertTrue({
            "qih_extractedjson", "qih_extractedmarkdown", "qih_draftresponse"
        }.issubset(controls))
        review_sections = [
            section for section in self.custom.findall(".//section")
            if section.attrib.get("name") in {
                "qih_ocr_target", "qih_draft_review",
                "qih_json_review", "qih_markdown_review",
            }
        ]
        review_fields = [
            control.attrib["datafieldname"]
            for section in review_sections
            for control in section.findall(".//control")
        ]
        self.assertEqual(
            review_fields,
            [
                "qih_ocrtargettemplate",
                "qih_draftresponse",
                "qih_extractedjson",
                "qih_extractedmarkdown",
            ],
        )
        heights = {
            cell.find("control").attrib["datafieldname"]: cell.attrib["rowspan"]
            for section in review_sections
            for cell in section.findall(".//cell")
            if cell.find("control") is not None
        }
        self.assertEqual(heights["qih_draftresponse"], "2")
        self.assertEqual(heights["qih_extractedjson"], "2")
        self.assertTrue(all(len(section.findall(".//control")) == 1 for section in review_sections))

    def test_schedule_template_catalog_preserves_common_quote_contract(self):
        from jsonschema import Draft7Validator

        templates = json.loads((PACKAGE / "blueprints/schedule-templates.json").read_bytes())
        self.assertEqual(set(templates), {"commercial-property-schedule", "personal-lines-schedule"})
        for key, template in templates.items():
            with self.subTest(template=key):
                Draft7Validator.check_schema(template["schema"])
                props = template["schema"]["properties"]
                self.assertIn("document_type", props)
                self.assertIn("items", props)
                self.assertIn("total_sum_insured", props)
                item = props["items"]["items"]
                self.assertTrue({"description", "sum_insured"}.issubset(item["properties"]))

    def test_extraction_schema_matches_environment_variable(self):
        schema = json.loads(self.env["qih_MotorFleetScheduleSchema"].findtext("defaultvalue"))
        self.assertEqual(schema, json.loads((PACKAGE / "schemas/motor-fleet-schedule.schema.json").read_bytes()))
        self.assertEqual(schema, json.loads((ROOT / "schemas/motor-fleet-schedule.json").read_bytes()))
        self.assertEqual(schema["properties"]["overall_confidence"]["maximum"], 1)
        self.assertIn("items", schema["required"])

    def test_http_action_regeneration_is_idempotent_and_preserves_privacy(self):
        intake = next(f for f in self.flows if "HTTP_Classify" in f["properties"]["definition"]["actions"])
        regenerated = deepcopy(intake)
        PACKER.wire_http_actions(regenerated)
        PACKER.wire_http_actions(regenerated)
        self.assertEqual(regenerated, intake)
        for name, action in PACKER.walk_actions(regenerated["properties"]["definition"]["actions"]):
            if name in {"Validate_classifier_response", "Compose_structured_ocr_request", "Invoke_structured_OCR"}:
                expected = {"inputs", "outputs"} if action["type"] == "OpenApiConnection" else {"inputs"}
                self.assertEqual(set(action["runtimeConfiguration"]["secureData"]["properties"]), expected)

    def test_run_history_privacy_uses_supported_action_settings(self):
        for flow in self.flows:
            for name, action in PACKER.walk_actions(flow["properties"]["definition"]["actions"]):
                with self.subTest(action=name, kind=action["type"]):
                    privacy = action.get("runtimeConfiguration", {}).get("secureData")
                    if action["type"] in {"Compose", "ParseJson", "Wait"}:
                        self.assertEqual(privacy, {"properties": ["inputs"]})
                    elif action["type"] in {"OpenApiConnection", "Select", "Query", "Table"}:
                        self.assertEqual(set(privacy["properties"]), {"inputs", "outputs"})
                    else:
                        self.assertIsNone(privacy)

    def test_xaml_namespace_prefixes_are_preserved(self):
        for path in SOURCE.rglob("*.xaml"):
            data = path.read_text()
            ET.fromstring(data)
            declared = set(re.findall(r"xmlns:([A-Za-z_][\w.-]*)=", data))
            used = set(re.findall(r"(?:[=\"{ (])([A-Za-z_][\w.-]*):[A-Za-z_]", data))
            # URI schemes and namespace declarations are not type prefixes.
            self.assertTrue((used - {"http", "https", "namespace", "clr-namespace", "xmlns"}).issubset(declared))

    def test_xml_serialization_preserves_document_declaration_presence(self):
        for prefix in (b"", b'<?xml version="1.0" encoding="utf-8"?>'):
            with self.subTest(declaration=bool(prefix)):
                doc = PACKER.expatbuilder.parseString(
                    prefix + b'<ImportExportXml xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><SolutionManifest/></ImportExportXml>',
                    namespaces=False,
                )
                serialized = PACKER.xml_bytes(doc)
                self.assertEqual(serialized.startswith(b"<?xml"), bool(prefix))
                self.assertEqual(ET.fromstring(serialized).tag, "ImportExportXml")

    def test_pack_is_deterministic_and_matches_source_exactly(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one.zip", Path(temp) / "two.zip"
            self.assertEqual(PACKER.pack(SOURCE, one), PACKER.pack(SOURCE, two))
            self.assertEqual(one.read_bytes(), two.read_bytes())
            with zipfile.ZipFile(one) as archive:
                files = {p.relative_to(SOURCE).as_posix(): p.read_bytes() for p in SOURCE.rglob("*") if p.is_file()}
                self.assertEqual(archive.namelist(), sorted(files))
                self.assertEqual(set(archive.namelist()), set(files))
                for name in archive.namelist():
                    self.assertEqual(archive.read(name), files[name])
                    self.assertEqual(archive.getinfo(name).date_time, (1980, 1, 1, 0, 0, 0))
                self.assertIsNone(archive.testzip())

    def test_pack_rejects_output_inside_source_and_unknown_files(self):
        with self.assertRaises(ValueError):
            PACKER.pack(SOURCE, SOURCE / "bad.zip")
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            source.mkdir()
            (source / "unexpected.bin").write_bytes(b"synthetic")
            with self.assertRaises(ValueError):
                PACKER.pack(source, Path(temp) / "bad.zip")

    def test_sanitizer_rejects_traversal_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp) / "unsafe.zip"
            destination = Path(temp) / "output"
            with zipfile.ZipFile(original, "w") as archive:
                archive.writestr("../outside.xml", "<test/>")
            with self.assertRaises(ValueError):
                PACKER.sanitize(original, destination)
            self.assertFalse(destination.exists())
            self.assertFalse((Path(temp) / "outside.xml").exists())

    @unittest.skipUnless(os.environ.get("POWER_PLATFORM_ORIGINAL_ARCHIVE"), "External original archive not supplied")
    def test_local_only_reproduction_and_sensitive_value_absence(self):
        original = Path(os.environ["POWER_PLATFORM_ORIGINAL_ARCHIVE"])
        with tempfile.TemporaryDirectory() as temp:
            result = PACKER.sanitize(original, Path(temp) / "source")
            committed = {p.relative_to(SOURCE).as_posix(): p.read_bytes() for p in SOURCE.rglob("*") if p.is_file()}
            # Boolean assertions intentionally avoid dumping private values on failures.
            self.assertTrue(result == committed, "Sanitized reproduction differs from checked-in source")
        with zipfile.ZipFile(original) as archive:
            manifest = ET.fromstring(archive.read("solution.xml"))
            original_custom = ET.fromstring(archive.read("customizations.xml"))
            for tag in ("formid", "savedqueryid"):
                before = {n.text for n in original_custom.findall(".//" + tag)}
                after = {n.text for n in self.custom.findall(".//" + tag)}
                self.assertTrue(before == after, "Component identity changed")
            self.assertTrue(
                {w.attrib["WorkflowId"] for w in original_custom.findall("Workflows/Workflow")}
                == {w.attrib["WorkflowId"] for w in self.custom.findall("Workflows/Workflow")},
                "Workflow component identity changed",
            )
            app = manifest.find(".//RootComponent[@type='80']").attrib["schemaName"]
            prefix, stem = app.split("_", 1)
            brand = re.sub("QuoteIntakeHub$", "", stem, flags=re.I)
            private_values = [brand]
            for member in archive.namelist():
                if "environmentvariabledefinitions" in member:
                    env = ET.fromstring(archive.read(member))
                    suffix = env.attrib["schemaname"].split("_", 1)[1].lower()
                    value = env.findtext("defaultvalue")
                    if value and suffix not in {"motorfleetscheduleschema", "demoratepercent", "confidencethreshold"}:
                        private_values.append(value)
            owned_files = list(PACKAGE.rglob("*")) + [
                ROOT / "docs/power-platform-runbook.md",
                ROOT / "docs/solution-export-assessment.md",
                Path(__file__),
            ]
            for file in owned_files:
                if not file.is_file() or file.suffix in (".pyc", ".zip"):
                    continue
                content = file.read_text(encoding="utf-8-sig")
                self.assertFalse(any(v.lower() in content.lower() for v in private_values if len(v) > 3),
                                 "An owned file contains source-specific data")
                self.assertFalse(re.search(rf"(?i)\b{re.escape(prefix)}_", content),
                                 "An owned file contains a source publisher identifier")


if __name__ == "__main__":
    unittest.main()
