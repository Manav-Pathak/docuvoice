"""Conservative extraction of final hospital statements and coordinate-based bill rows."""
from __future__ import annotations

import re

from backend.services.medical_extraction import money, parse_date

EXPENSE_LABELS = {
    "hospitalisation_expenses": r"hospitali[sz]ation expenses",
    "ambulance_reimbursement": r"ambulance charges",
    "pre_hospitalisation_expenses": r"pre[- ]hospitali[sz]ation expenses",
    "post_hospitalisation_expenses": r"post[- ]hospitali[sz]ation expenses",
    "organ_donor_expenses": r"organ donor expenses",
    "air_ambulance_expenses": r"air ambulance (?:cover|charges)",
    "alternative_treatment_expenses": r"alternative treatments",
    "non_medical_expenses": r"non[- ]medical expenses",
    "total_medical_expenses": r"total expenses",
    "medical_claimed_amount": r"total claimed amount",
}


def extract_billing(reader, add, address_components):
    def find(label, accept=lambda value: bool(value.strip())):
        return reader.find(label, accept)

    patient = find(r"patient(?: name)?", lambda v: bool(re.match(r"[A-Za-z .'-]+", v)))
    if patient:
        parts = [part.strip() for part in patient.split("|")]
        if re.fullmatch(r"[A-Za-z .'-]+", parts[0]):
            add("patient_full_name", parts[0], parts[0].title())
        if age := re.search(r"\b(\d{1,3})\s*years?\b", patient, re.IGNORECASE):
            add("patient_age_years", age[1])
        if gender := re.search(r"\b(male|female|transgender)\b", patient, re.IGNORECASE):
            add("patient_gender", gender[1], gender[1].lower())

    for key, label in {"admission_date": r"admission(?: date)?", "discharge_date": r"discharge(?: date)?"}.items():
        if value := find(label, lambda v: parse_date(v) is not None):
            add(key, value, parse_date(value))
    for key, label in {"ip_number": r"ip (?:no\.?|number)", "patient_uhid": r"uhid", "statement_number": r"statement (?:no\.?|number)"}.items():
        if value := find(label):
            add(key, value)
    for key, label in EXPENSE_LABELS.items():
        if value := find(label, lambda v: money(v) is not None):
            add(key, value, money(value))

    # A billing statement has an issuer header, distinct from the patient's address.
    headings = [f for f in reader.fragments if re.search(r"hospital billing statement", f.text, re.IGNORECASE) and f.bbox]
    if headings:
        heading = headings[0]
        before = [f for f in reader.fragments if f.bbox and reader._same_region(f, heading) and f.bbox[3] < heading.bbox[1]]
        names = [f for f in before if re.search(r"(?:medical cent(?:re|er)|hospital|clinic)\b", f.text, re.IGNORECASE)]
        if names:
            name = names[-1]
            add("provider_name", name.text, name.text.title())
            address = " ".join(f.text for f in before if f.bbox[1] > name.bbox[3])
            if address:
                add("provider_address", address)
                for key, value in address_components(address).items():
                    add(f"provider_{key}", value)
                if pin := re.search(r"\b[1-9]\d{5}\b", address):
                    add("provider_pincode", pin[0])

    # Establish columns from the header, then bound rows by bill-number anchors.
    for header in reader.fragments:
        if not header.bbox or not re.fullmatch(r"bill\s+no\.?", header.text.strip(), re.IGNORECASE):
            continue
        height = max(header.bbox[3] - header.bbox[1], 1)
        same = [f for f in reader.fragments if f.bbox and reader._same_region(header, f)]
        column_labels = {"date": r"date", "issuer": r"issued by", "purpose": r"towards", "amount": r"amount(?:\s*\(.*\))?"}
        columns = {"number": header}
        for column, pattern in column_labels.items():
            matches = [f for f in same if abs(f.bbox[1] - header.bbox[1]) <= height and re.fullmatch(pattern, f.text.strip(), re.IGNORECASE)]
            if matches:
                columns[column] = matches[0]
        if len(columns) != 5:
            continue
        centers = {key: (f.bbox[0] + f.bbox[2]) / 2 for key, f in columns.items()}
        # Use column starts between text columns; right-aligned amounts start far
        # right of their centred header and must still remain in the amount column.
        starts = {"number": header.bbox[0] - height, "date": columns["date"].bbox[0] - height,
                  "issuer": columns["issuer"].bbox[0] - height,
                  "purpose": columns["purpose"].bbox[0] - height,
                  "amount": (centers["purpose"] + centers["amount"]) / 2}
        anchors = [f for f in same if f.bbox[1] > header.bbox[3]
                   and abs(f.bbox[0] - header.bbox[0]) < height * 3
                   and re.fullmatch(r"[A-Z0-9]+(?:[/-][A-Z0-9]+)+", f.text.strip())]
        anchors.sort(key=lambda f: f.bbox[1])
        for row, anchor in enumerate(anchors, 1):
            low = anchor.bbox[1] - height
            high = anchors[row].bbox[1] - height if row < len(anchors) else anchor.bbox[3] + height * 2
            cells = {key: [] for key in columns}
            serial = []
            for f in same:
                if not low <= (f.bbox[1] + f.bbox[3]) / 2 < high:
                    continue
                x = f.bbox[0]
                if x < starts["number"]:
                    serial.append(f.text)
                    continue
                column = max((key for key, start in starts.items() if x >= start), key=lambda key: starts[key])
                cells[column].append(f.text.strip())
            values = {key: " ".join(parts) for key, parts in cells.items()}
            if parse_date(values["date"]) is None or money(values["amount"]) is None:
                continue
            add(f"bill_{row}_serial", str(row))
            for key, value in values.items():
                normalized = parse_date(value) if key == "date" else money(value) if key == "amount" else value
                add(f"bill_{row}_{key}", value, normalized)
