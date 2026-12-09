from __future__ import annotations

import json
import re
from pathlib import Path

from backend.models import ExtractedField, FieldOption, FormSchema, FormState, FormValue
from backend.services.address_lines import address_groups, apply_address_lines
from backend.services.form_semantics import (
    CORRESPONDENCE_PREFIX,
    KYC_AADHAAR_NUMBER,
    KYC_AADHAAR_PROOF,
)
from backend.services.optima_defaults import PAGE_7_DEFAULTS
from backend.services.validation import matching_policy_member

MEDICAL_DOCUMENT_TYPES = {"medical_admission", "hospital_billing", "hospital_discharge"}

# Match the kind of personal information, regardless of the person's role in
# the source. Hospital, witness, bank and third-party fields have separate keys.
PERSONAL_FIELDS = {
    "address": {"address", "insured_address", "driver_address", "patient_address", "health_policyholder_address", "motor_insured_address", "kyc_address"},
    "pan": {"pan_number", "payee_pan_number", "kyc_pan_number"},
    "aadhaar": {"aadhaar_number", KYC_AADHAAR_NUMBER},
    "passport": {"passport_number", "kyc_passport_number"},
    "voter_id": {"voter_id_number", "kyc_voter_id_number"},
    "licence": {"driving_license_number", "kyc_driving_license_number"},
    "dob": {"date_of_birth", "driver_date_of_birth", "patient_date_of_birth", "kyc_date_of_birth"},
    "gender": {"gender", "patient_gender", "kyc_gender"},
    "name": {"full_name", "insured_full_name", "driver_full_name", "patient_full_name", "policyholder_full_name", "health_policyholder_full_name", "motor_insured_full_name", "kyc_full_name"},
    "phone": {"phone_number", "driver_phone_number", "health_policyholder_phone_number", "motor_phone_number", "kyc_phone_number", "contact_details"},
    "email": {"email", "driver_email", "patient_email", "health_policyholder_email", "motor_email", "kyc_email"},
    "city": {"city", "driver_city", "health_policyholder_city", "motor_city", "kyc_city"},
    "state": {"state", "driver_state", "health_policyholder_state", "motor_state", "kyc_state"},
    "pincode": {"pincode", "driver_pincode", "health_policyholder_pincode", "motor_pincode", "kyc_pincode"},
}
PERSONAL_KIND = {key: kind for kind, keys in PERSONAL_FIELDS.items() for key in keys}
MEMBER_KIND = {"full_name": "name", "date_of_birth": "dob", "gender": "gender"}
KYC_ADDRESS_PREFIX = re.compile(r"^flat\s+no\b.*?\bgokhale\s+road\b[\s,.;:-]*", re.IGNORECASE)


class FormSchemaService:
    def __init__(self, schema_dir: Path) -> None:
        self.schema_dir = schema_dir

    def list(self) -> list[FormSchema]:
        schemas = []
        for path in sorted(self.schema_dir.glob("*.json")):
            schemas.append(
                FormSchema.model_validate_json(path.read_text(encoding="utf-8"))
            )
        return schemas

    def get(self, schema_id: str) -> FormSchema:
        path = self.schema_dir / f"{schema_id}.json"
        if not path.is_file():
            raise KeyError(schema_id)
        return FormSchema.model_validate_json(path.read_text(encoding="utf-8"))

    def populate(self, schema: FormSchema, documents, existing: FormState | None = None) -> FormState:
        documents = list(documents)
        patient_definitions = [f for f in schema.fields if f.semantic_key == "patient_full_name"]
        selected_patient = next((existing.fields[f.key].value for f in patient_definitions
                                 if existing and f.key in existing.fields
                                 and existing.fields[f.key].source == "user" and existing.fields[f.key].value), None)
        patient_candidates = []
        billing_patients = []
        members = []
        for document in documents:
            if "patient_full_name" in document.fields:
                patient_candidates.append((document.filename, document.fields["patient_full_name"]))
                if document.document_type == "hospital_billing":
                    billing_patients.append(document.fields["patient_full_name"])
            for key, field in document.fields.items():
                if re.fullmatch(r"insured_member_\d+_full_name", key):
                    patient_candidates.append((document.filename, field))
                    members.append((document, key.removesuffix("full_name"), field))
        identities = {self._person_key(field.normalized_value) for _, field in patient_candidates}
        patient_cleared = any(existing and f.key in existing.fields and existing.fields[f.key].user_edited
                              and not existing.fields[f.key].value for f in patient_definitions)
        billing_identities = {self._person_key(field.normalized_value) for field in billing_patients}
        if selected_patient is None and not patient_cleared and len(billing_identities) == 1:
            # A family policy lists possible insureds, not competing bill sources.
            # Prefer the sole billed patient; never silently combine another
            # person's admission note. Explicit user selections still take priority.
            selected_patient = billing_patients[0].normalized_value
        if selected_patient is None and not patient_cleared and len(identities) == 1:
            selected_patient = patient_candidates[0][1].normalized_value

        member_names = [field.normalized_value for _, _, field in members]
        matched_member = matching_policy_member(selected_patient or "", member_names)
        values_by_key: dict[str, list[tuple[str, object]]] = {}
        personal = {}
        held_by_key: dict[str, list[str]] = {}
        for document in documents:
            medical = document.document_type in MEDICAL_DOCUMENT_TYPES
            name = document.fields.get("patient_full_name")
            selected = bool(selected_patient and name and (
                self._person_key(name.normalized_value) == self._person_key(selected_patient)
                or (matched_member and matching_policy_member(name.normalized_value, member_names) == matched_member)
            ))
            for key, extracted in document.fields.items():
                member_key = re.fullmatch(r"insured_member_\d+_(.+)", key)
                kind = PERSONAL_KIND.get(key) or (MEMBER_KIND.get(member_key[1]) if member_key else None)
                if kind:
                    personal.setdefault(kind, []).append((document.filename, extracted))
                if patient_definitions and medical and not selected:
                    held_by_key.setdefault(key, []).append(document.filename)
                    continue
                values_by_key.setdefault(key, []).append((document.filename, extracted))
        if patient_definitions:
            values_by_key["patient_full_name"] = patient_candidates
            for document, prefix, member in members:
                if matched_member and self._person_key(member.normalized_value) == self._person_key(matched_member):
                    for source, target in (("date_of_birth", "patient_date_of_birth"), ("gender", "patient_gender"), ("relationship", "patient_relationship")):
                        if field := document.fields.get(prefix + source):
                            values_by_key.setdefault(target, []).append((document.filename, field))
        form_values: dict[str, FormValue] = {}
        has_kyc_address = bool(values_by_key.get("kyc_address") or personal.get("address"))
        for definition in schema.fields:
            source_key = definition.semantic_key or definition.key
            default = PAGE_7_DEFAULTS.get(definition.pdf_field_name)
            personal_kind = PERSONAL_KIND.get(source_key)
            corresponding = definition.key.startswith(CORRESPONDENCE_PREFIX)
            candidates = self._candidates_for(source_key, values_by_key)
            preferred = {candidate.normalized_value for _, candidate in candidates} if personal_kind == "name" else set()
            if personal_kind:
                candidates = [*candidates, *personal.get(personal_kind, [])]
            elif source_key in {"kyc_first_name", "kyc_middle_name", "kyc_last_name", "kyc_state_code"}:
                candidates = self._candidates_for(source_key, {
                    "kyc_full_name": personal.get("name", []), "kyc_state": personal.get("state", []),
                })
            if source_key == "kyc_address":
                candidates = [
                    (filename, candidate.model_copy(update={
                        "normalized_value": KYC_ADDRESS_PREFIX.sub("", candidate.normalized_value)
                        or candidate.normalized_value,
                    }))
                    for filename, candidate in candidates
                ]
            if has_kyc_address and corresponding:
                # Keep the sample correspondence address together as a fallback.
                default = None
            if source_key == "authorized_vehicle_type" and definition.options:
                candidates = self._vehicle_choices(candidates, definition.options)
            elif definition.field_type == "radio" and definition.options:
                def choice_key(value, semantic=source_key):
                    # KYC uses choices such as 'M - Male', unlike the claim's
                    # 'Male'. Keep the PDF's exact export choice after matching.
                    value = re.sub(r"^[MFT]\s*-\s*", "", value, flags=re.IGNORECASE) if semantic in {"patient_gender", "kyc_gender"} else value
                    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
                candidates = [(name, c.model_copy(update={"normalized_value": option}))
                              for name, c in candidates for option in definition.options
                              if choice_key(option) == choice_key(c.normalized_value)]
            evidence_by_value = {}
            for _, candidate in candidates:
                evidence = evidence_by_value.setdefault(candidate.normalized_value, [])
                evidence.extend(item for item in candidate.evidence if item not in evidence)
            options = [
                FieldOption(value=value, evidence=evidence)
                for value, evidence in evidence_by_value.items()
            ]
            if corresponding and default:
                form_values[definition.key] = FormValue(value=default, source="default", options=options)
            elif candidates and (len(options) == 1 or len(preferred) == 1 or (source_key == "patient_full_name" and selected_patient)):
                filename, candidate = next(((name, candidate) for name, candidate in candidates
                    if (source_key == "patient_full_name" and selected_patient
                        and self._person_key(candidate.normalized_value) == self._person_key(selected_patient))
                    or (len(preferred) == 1 and candidate.normalized_value in preferred)), candidates[0])
                evidence = candidate.evidence[0] if candidate.evidence else None
                form_values[definition.key] = FormValue(
                    value=candidate.normalized_value,
                    source="document",
                    source_document_id=evidence.document_id if evidence else None,
                    source_document_name=filename,
                    confidence=evidence.ocr_score if evidence else None,
                    options=options,
                )
            elif len(options) > 1:
                form_values[definition.key] = FormValue(
                    source="conflict", options=options
                )
            else:
                note = None
                if source_key in held_by_key:
                    sources = ", ".join(dict.fromkeys(held_by_key[source_key]))
                    note = f"Found in {sources}. Choose its patient in Patient for medical documents to use these values."
                    if selected_patient:
                        note = f"Found in {sources} for a different patient. Change Patient for medical documents to use these values."
                if default and not definition.read_only and (not definition.options or default in definition.options):
                    form_values[definition.key] = FormValue(value=default, source="default")
                else:
                    form_values[definition.key] = FormValue(mapping_note=note)
        edited_addresses = set()
        for group in address_groups(schema.fields):
            keys = [field.key for field in group]
            if existing and any(
                key in existing.fields and (existing.fields[key].source == "user" or existing.fields[key].user_edited)
                for key in keys
            ):
                edited_addresses.update(keys)
            elif (
                form_values[keys[0]].source == "document"
                and not any(form_values[key].value for key in keys[1:])
            ):
                apply_address_lines(form_values, group, selected=True)
        if existing:
            for key, value in existing.fields.items():
                if key in form_values and (key in edited_addresses or value.source == "user" or value.user_edited):
                    # Keep fresh choices but retain deliberate user edits.
                    form_values[key] = value.model_copy(update={"options": form_values[key].options})
        self.sync_kyc_aadhaar(schema, form_values)
        return FormState(schema_id=schema.id, title=schema.title, fields=form_values)

    @staticmethod
    def sync_kyc_aadhaar(schema: FormSchema, fields: dict[str, FormValue]) -> None:
        uid_field = next((field for field in schema.fields if field.semantic_key == KYC_AADHAAR_NUMBER), None)
        proof_field = next((field for field in schema.fields if field.semantic_key == KYC_AADHAAR_PROOF), None)
        if uid_field is None or proof_field is None or fields[proof_field.key].user_edited:
            return
        if re.fullmatch(r"[0-9]{12}", re.sub(r"[\s-]", "", fields[uid_field.key].value)):
            value = proof_field.options[0] if proof_field.options else "true"
            fields[proof_field.key] = FormValue(value=value, source="default")
        else:
            fields[proof_field.key] = FormValue()

    @staticmethod
    def _person_key(value):
        return re.sub(r"[^a-z0-9]", "", re.sub(r"^(?:mr|mrs|ms|dr)\.?\s+", "", value.lower()))

    @staticmethod
    def _candidates_for(
        source_key: str, values_by_key: dict[str, list[tuple[str, object]]]
    ) -> list[tuple[str, object]]:
        if source_key in {"kyc_first_name", "kyc_middle_name", "kyc_last_name"}:
            result = []
            for filename, field in values_by_key.get("kyc_full_name", []):
                parts = re.sub(r"^(?:mr|mrs|ms|dr)\.?\s+", "", field.normalized_value, flags=re.IGNORECASE).split()
                value = parts[0] if source_key == "kyc_first_name" else parts[-1] if source_key == "kyc_last_name" and len(parts) > 1 else " ".join(parts[1:-1]) if source_key == "kyc_middle_name" else ""
                if value:
                    result.append((filename, field.model_copy(update={"normalized_value": value})))
            return result
        if source_key == "kyc_state_code":
            codes = {"maharashtra": "MH", "karnataka": "KA", "gujarat": "GJ", "delhi": "DL", "tamil nadu": "TN"}
            return [(filename, field.model_copy(update={"normalized_value": codes[field.normalized_value.lower()]}))
                    for filename, field in values_by_key.get("kyc_state", []) if field.normalized_value.lower() in codes]
        if source_key == "hospital_doctor_name_address":
            result = []
            for filename, candidate in values_by_key.get("provider_name", []):
                doctor = next((c.normalized_value for _, c in values_by_key.get("admitting_doctor_details", [])
                               if c.evidence and candidate.evidence and c.evidence[0].document_id == candidate.evidence[0].document_id), "")
                doctor = re.split(r"\s+-\s+(?:Department|Dept)\b", doctor, maxsplit=1, flags=re.IGNORECASE)[0]
                value = f"{doctor}; {candidate.normalized_value}" if doctor else candidate.normalized_value
                result.append((filename, candidate.model_copy(update={"normalized_value": value})))
            return result
        if source_key == "insured_full_name":
            return values_by_key.get(source_key, []) or values_by_key.get("full_name", [])
        if source_key == "driver_full_name":
            candidates = []
            for filename, candidate in values_by_key.get(source_key, []):
                compact = re.sub(r"\s", "", candidate.normalized_value).lower()
                spelling = [c for _, c in values_by_key.get("full_name", [])
                            if re.sub(r"\s", "", c.normalized_value).lower() == compact]
                best = max(spelling + [candidate], key=lambda c: len(c.normalized_value.split()))
                candidates.append((filename, candidate.model_copy(update={"normalized_value": best.normalized_value})))
            return candidates
        if source_key in {"insured_address", "driver_address"}:
            return values_by_key.get(source_key, []) + values_by_key.get("address", [])
        if source_key in {"driver_city", "driver_pincode", "driver_email", "driver_phone_number"}:
            return values_by_key.get(source_key, []) or values_by_key.get(source_key.removeprefix("driver_"), [])
        name_sources = {
            "first_name": "full_name", "last_name": "full_name",
            "policyholder_first_name": "policyholder_full_name", "policyholder_last_name": "policyholder_full_name",
            "patient_first_name": "patient_full_name", "patient_last_name": "patient_full_name",
        }
        if source_key not in name_sources:
            return values_by_key.get(source_key, [])

        transformed: list[tuple[str, object]] = []
        for filename, candidate in values_by_key.get(name_sources[source_key], []):
            if not isinstance(candidate, ExtractedField):
                continue
            parts = candidate.normalized_value.split()
            if not parts:
                continue
            if source_key.endswith("last_name"):
                value = parts[-1]
            else:
                value = " ".join(parts[:-1]) if len(parts) > 1 else parts[0]
            transformed.append(
                (
                    filename,
                    candidate.model_copy(
                        update={"key": source_key, "value": value, "normalized_value": value}
                    ),
                )
            )
        return transformed

    @staticmethod
    def _vehicle_choices(candidates, options):
        aliases = {"LMV": "lmv", "MCWG": "motorcycle", "MCWOG": "motorcycle", "TRANS": "transport", "HMV": "transport", "HGV": "transport"}
        result = []
        for filename, candidate in candidates:
            classes = {aliases.get(v.strip().upper(), v.strip().lower()) for v in candidate.normalized_value.split(",")}
            for option in options:
                if option.lower() in classes:
                    result.append((filename, candidate.model_copy(update={"normalized_value": option})))
        return result

    @staticmethod
    def as_public_summary(schema: FormSchema) -> dict:
        return json.loads(schema.model_dump_json())
