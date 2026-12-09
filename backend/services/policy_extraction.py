"""Policy-domain fields and insured-member rows; premiums are never claim expenses."""
from __future__ import annotations

import re

from backend.services.medical_extraction import parse_date


def extract_policy(reader, fields, add):
    text = "\n".join(reader.lines)
    health = bool(re.search(r"optima|health insurance|health policy|insured person.?s details and sum insured", text, re.IGNORECASE))
    prefix = "health_policyholder_" if health else "motor_"
    for key, target in {"policy_number": "health_policy_number" if health else "motor_policy_number",
                        "insured_full_name": prefix + ("full_name" if health else "insured_full_name"),
                        "insured_address": prefix + ("address" if health else "insured_address"),
                        "pincode": prefix + "pincode", "city": prefix + "city", "state": prefix + "state",
                        "email": prefix + "email", "phone_number": prefix + "phone_number"}.items():
        if key in fields:
            field = fields[key]
            add(target, field.value, field.normalized_value)
    for key, pattern in {"start_date": r"(?:period of insurance\s*:?\s*)?from\s*:?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})",
                         "end_date": r"to\s*:?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{4})"}.items():
        if (match := re.search(pattern, text, re.IGNORECASE)) and (value := parse_date(match[1])):
            add(("health_policy_" if health else "motor_policy_") + key, match[1], value)
    if not health:
        for key, pattern in {"vehicle_make": r"(?:vehicle\s+)?make", "vehicle_model": r"(?:vehicle\s+)?model",
                             "vehicle_registration_date": r"(?:date of registration|registration date)"}.items():
            if value := reader.find(pattern, lambda v: 1 < len(v) < 70):
                if key.endswith("date"):
                    if parsed := parse_date(value):
                        add(key, value, parsed)
                else:
                    add(key, value)
        if re.search(r"private car|private vehicle", text, re.IGNORECASE):
            add("vehicle_class", "Private")
        elif re.search(r"two wheeler|two-wheeler", text, re.IGNORECASE):
            add("vehicle_class", "Two Wheeler")
        return

    # The address is in the addressee block of this schedule, with no Address label.
    names = [f for f in reader.fragments if f.bbox and re.match(r"^(?:Mr|Mrs|Ms)\.?\s+[A-Za-z]", f.text, re.IGNORECASE)
             and not re.search(r"policyholder", f.text, re.IGNORECASE)]
    for name in names:
        height = max(name.bbox[3] - name.bbox[1], 1)
        lines = [f.text for f in reader.fragments if f.bbox and reader._same_region(name, f)
                 and 0 < f.bbox[1] - name.bbox[1] < height * 5
                 and abs(f.bbox[0] - name.bbox[0]) < height * 2]
        address = []
        for line in lines:
            if re.match(r"contact|email|dear|date", line, re.IGNORECASE):
                break
            address.append(line)
            if re.search(r"\b[1-9]\d{5}\b", line):
                value = " ".join(address)
                add("health_policyholder_address", value)
                if pin := re.search(r"\b[1-9]\d{5}\b", value):
                    add("health_policyholder_pincode", pin[0])
                break

    # DOB anchors identify rows; x positions keep adjacent people and nominee
    # columns apart even when the PDF's text extraction order is shuffled.
    headers = [f for f in reader.fragments if f.bbox and "insured person" in f.text.lower() and f.bbox[0] < 60]
    count = 0
    seen = set()
    for header in headers:
        height = max(header.bbox[3] - header.bbox[1], 1)
        region = [f for f in reader.fragments if f.bbox and reader._same_region(header, f)]
        dobs = [f for f in region if re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", f.text)
                and f.bbox[1] > header.bbox[3] and 85 < f.bbox[0] - header.bbox[0] < 180]
        dobs.sort(key=lambda f: f.bbox[1])
        for dob in dobs:
            center = (dob.bbox[1] + dob.bbox[3]) / 2
            row = [f for f in region if abs((f.bbox[1] + f.bbox[3]) / 2 - center) < height * 1.2]
            # The member name is the leftmost column; read its wrapped lines.
            name_parts = [f.text for f in row if abs(f.bbox[0] - header.bbox[0]) < height * 2 and f.bbox[2] < dob.bbox[0]]
            name = " ".join(name_parts).strip()
            if not name or not re.fullmatch(r"[A-Za-z .'-]+", name) or name.lower() in seen:
                continue
            gender = next((m[0] for f in row if (m := re.match(r"male|female|transgender", f.text, re.IGNORECASE))), None)
            relation = next((f.text for f in row if re.fullmatch(r"self|spouse|son|daughter|child|father|mother", f.text, re.IGNORECASE)), None)
            if not gender or not relation:
                continue
            seen.add(name.lower())
            count += 1
            add(f"insured_member_{count}_full_name", name, name.title())
            date_text = re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", dob.text)[0]
            if parsed := parse_date(date_text):
                add(f"insured_member_{count}_date_of_birth", date_text, parsed)
            add(f"insured_member_{count}_gender", gender, gender.lower())
            add(f"insured_member_{count}_relationship", relation, "Child" if relation.lower() in {"son", "daughter"} else relation.title())
