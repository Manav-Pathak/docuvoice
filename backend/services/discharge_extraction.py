"""Read the labelled hospital discharge summary and claim-information sheet."""
from __future__ import annotations

import re

from backend.services.medical_extraction import money, parse_date


def extract_discharge(reader, add):
    def find(label):
        return reader.find(label, lambda value: bool(value.strip()))

    def copy(label, field, normalize=str.strip):
        if (raw := find(label)) and (value := normalize(raw)):
            add(field, raw, value)

    for label, field in {
        "patient name": "patient_full_name",
        "ip registration number": "ip_number",
        "type of admission": "admission_type",
        "room category": "room_category",
        "treating doctor": "admitting_doctor_details",
        "hospital phone": "provider_phone_number",
    }.items():
        copy(label, field)
    for role in ("doctor", "hospital"):
        copy(f"{role} registration and state", f"{role}_registration",
             lambda value: re.sub(r"\s+-\s+Maharashtra$", " - MH", value, flags=re.IGNORECASE))
    copy("qualification", "doctor_qualification", lambda value: value.split(" - ", 1)[0])
    copy("date of birth", "patient_date_of_birth", parse_date)
    copy("symptoms first noted", "symptom_onset_date", parse_date)
    copy("total claimed amount", "medical_claimed_amount", money)
    copy("discharge status", "discharge_status", lambda value: next((status for status in (
        "Discharged to Home", "Discharged to another Hospital", "Deceased"
    ) if value.casefold().startswith(status.casefold())), None))
    if value := find(r"age at admission\s*/\s*sex"):
        if age := re.match(r"(\d+)\s+years?", value, re.IGNORECASE):
            add("patient_age_years", age[1])
        if gender := re.search(r"\b(male|female|transgender)\b", value, re.IGNORECASE):
            add("patient_gender", gender[1], gender[1].lower())
    for event in ("admission", "discharge"):
        if value := find(f"{event} date and time"):
            if date := parse_date(value):
                add(f"{event}_date", value, date)
            if clock := re.search(r"\b(0?[1-9]|1[0-2]):([0-5]\d)\s*(AM|PM)\b", value, re.IGNORECASE):
                hour = int(clock[1]) % 12 + (12 if clock[3].upper() == "PM" else 0)
                add(f"{event}_time", clock[0], f"{hour:02d}:{clock[2]}")

    for label, fields in (
        ("hospital name and id", ("provider_name", "provider_id")),
        (r"hospital pan\s*/\s*inpatient beds", ("hospital_pan", "hospital_beds")),
    ):
        if (raw := find(label)) and "/" in raw:
            for field, value in zip(fields, raw.rsplit("/", 1), strict=True):
                if value.strip():
                    add(field, value.strip())
    copy("network status", "hospital_network_status", lambda value: value.replace("-", " ").title())
    for label, field in (
        (r"pre[- ]?authori[sz]ation obtained", "preauthorization_obtained"),
        (r"hospitali[sz]ation due to injury", "hospitalization_due_to_injury"),
        ("medico-legal case", "medico_legal"),
    ):
        copy(label, field, lambda value: value.split(".", 1)[0].strip().title() if re.match(r"^(yes|no)(?:\.|$)", value, re.IGNORECASE) else None)
    if (injury := find(r"hospitali[sz]ation due to injury")) and "medical illness" in injury.casefold():
        add("hospitalization_reason", injury, "Illness")
    if (preauth := find(r"pre[- ]?authori[sz]ation obtained")) and preauth.lower().startswith("no."):
        add("preauthorization_reason", preauth.split(".", 1)[1].strip())

    for label, field in (("primary diagnosis", "primary_diagnosis_code"), ("additional diagnosis", "additional_diagnosis_code")):
        copy(label, field, lambda value: value.split(" - ", 1)[0])
    copy("co-morbidities", "diagnosis_comorbidities")
    if (procedure := find("treatment and procedure code")) and (
        code := re.search(r"ICD-10-PCS\s+([A-Z0-9]{7})\b", procedure, re.IGNORECASE)
    ):
        add("procedure_code", code[1])
        add("procedure_description", procedure[:code.start()].rstrip(" ("))
    if (facilities := reader.block("facilities")) and "ot and icu available" in facilities.casefold():
        add("hospital_has_ot", facilities, "Yes")
        add("hospital_has_icu", facilities, "Yes")
        others = facilities.split(".", 1)[1].strip() if "." in facilities else ""
        if others:
            add("hospital_other_facilities", others)
    if (declaration := find("date and place")) and "," in declaration and (date := parse_date(declaration)):
        add("hospital_declaration_date", declaration, date)
        add("hospital_declaration_place", declaration.rsplit(",", 1)[1].strip())
