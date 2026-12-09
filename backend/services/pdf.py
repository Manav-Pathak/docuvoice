from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import pymupdf
from pypdf import PdfReader

from backend.models import AddressLineLayout, FormFieldDefinition, FormSchema, FormState
from backend.services.address_lines import (
    address_groups,
    address_line_fits,
    boxed_address_text,
    is_address_field,
    split_address,
)
from backend.services.field_rules import LABELS
from backend.services.form_semantics import claim_section, claim_semantic
from backend.services.image_assets import fill_image_slots, image_slot_kind


class AcroFormError(ValueError):
    """Raised when an uploaded PDF cannot be used as an AcroForm template."""

    def __init__(self, message: str, *, field_key: str | None = None) -> None:
        super().__init__(message)
        self.field_key = field_key


@dataclass(frozen=True)
class AcroFormInspection:
    schema: FormSchema
    page_count: int
    field_count: int


def _plain_name(value: object) -> str:
    value = str(value or "").strip().lstrip("/")
    return re.sub(r"#([0-9a-fA-F]{2})", lambda match: chr(int(match[1], 16)), value)


def _set_button_group(document, widgets, value, definition):
    """Write each /AS and its canonical /V, including explicit Off values.

    Updating radio widgets in page order can reset the group's value when a
    later, unselected child is updated. Existing appearance streams are retained.
    """
    available = []
    for widget in widgets:
        states = (widget.button_states() or {}).get("normal", [])
        available.extend((widget, state) for state in states if _plain_name(state).lower() != "off")
    selected = next(((widget, state) for widget, state in available if _plain_name(state).casefold() == value.casefold()), None)
    if selected is None and value.lower() in {"1", "true", "yes", "on", "checked"} and definition.field_type == "checkbox":
        selected = available[0] if available else None
    if value and value.lower() not in {"off", "false", "no", "unchecked"} and selected is None:
        raise AcroFormError(f"{definition.label} has no matching PDF choice.")
    for widget in widgets:
        state = selected[1] if selected and widget.xref == selected[0].xref else "Off"
        document.xref_set_key(widget.xref, "AS", "/" + state)
        parent_type, parent = document.xref_get_key(widget.xref, "Parent")
        field_xref = int(parent.split()[0]) if parent_type == "xref" else widget.xref
        document.xref_set_key(field_xref, "V", "/" + (selected[1] if selected else "Off"))


def _number_boxes(page, widget, counts=(6, 8)):
    """Find printed character boxes, preserving gaps between groups."""
    rect = widget.rect
    edges = set()
    boxes = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "re":
                box = item[1]
                if abs(box.y0 - rect.y0) < 1 and abs(box.y1 - rect.y1) < 1:
                    if box.width < 20 and box.x0 >= rect.x0 - 1 and box.x1 <= rect.x1 + 1:
                        boxes.append(box)
                    for x in (box.x0, box.x1):
                        if rect.x0 - 1 <= x <= rect.x1 + 1:
                            edges.add(round(x, 1))
            elif item[0] == "l":
                left, right = item[1:3]
                if abs(left.x - right.x) < 0.2 and rect.x0 - 1 <= left.x <= rect.x1 + 1 and min(left.y, right.y) <= rect.y0 + 1 and max(left.y, right.y) >= rect.y1 - 1:
                    edges.add(round(left.x, 1))
    if len(boxes) in counts:
        return sorted(boxes, key=lambda box: box.x0)
    count = len(edges) - 1
    if 6 in counts and count not in counts and re.fullmatch(r"Part A - Details of Bills Enclosed - Row \d+ - Date", widget.field_name):
        count = 6
    if count in counts:
        return [pymupdf.Rect(rect.x0 + i * rect.width / count, rect.y0,
                            rect.x0 + (i + 1) * rect.width / count, rect.y1) for i in range(count)]
    return []


def _number_box_appearance(document, page, widget, boxes, value):
    """Centre digits in the source's actual boxes, including grouped-date gaps."""
    font_xref = page.insert_font(fontname="cour")
    rect = widget.rect
    size = min(9, min(box.height for box in boxes) - 2)
    commands = [f"q BT /FDate {size:.3f} Tf 0 g"]
    for box, digit in zip(boxes, value, strict=True):
        x = (box.x0 + box.x1) / 2 - rect.x0 - size * 0.3
        y = (rect.height - size * 0.75) / 2
        commands.append(f"1 0 0 1 {x:.3f} {y:.3f} Tm ({digit}) Tj")
    commands.append("ET Q")
    appearance = document.get_new_xref()
    document.update_object(appearance, f"<< /Type /XObject /Subtype /Form /BBox [0 0 {rect.width} {rect.height}] /Resources << /Font << /FDate {font_xref} 0 R >> >> >>")
    document.update_stream(appearance, "\n".join(commands).encode("ascii"))
    document.xref_set_key(widget.xref, "AP", f"<< /N {appearance} 0 R >>")


def _clear_bill_amount_grid(page, amount_widgets):
    """Remove the original digit grid inside the amount column."""
    if not amount_widgets:
        return
    first = min(widget.rect.y0 for widget in amount_widgets)
    last = max(widget.rect.y1 for widget in amount_widgets)
    left = min(widget.rect.x0 for widget in amount_widgets)
    right = max(widget.rect.x1 for widget in amount_widgets)
    horizontal = {}
    vertical = []
    for drawing in page.get_drawings():
        stroke = (drawing.get("color") or (0.5, 0.5, 0.5), drawing.get("width") or 0.4)
        for item in drawing["items"]:
            if item[0] == "re" and drawing.get("color"):
                rect = item[1]
                if rect.x0 < left - 2 and rect.x1 > right - 2:
                    for y in (rect.y0, rect.y1):
                        if first - 2 <= y <= last + 2:
                            horizontal[y] = stroke
            if item[0] != "l":
                continue
            start, end = item[1:3]
            if (abs(start.x - end.x) < 0.1 and left - 2 < start.x < right - 2
                    and min(start.y, end.y) >= first - 1 and max(start.y, end.y) <= last + 2):
                vertical.append((start.x, min(start.y, end.y), max(start.y, end.y)))
            if (abs(start.y - end.y) < 0.1 and first - 2 <= start.y <= last + 2
                    and min(start.x, end.x) < left - 2 and max(start.x, end.x) > right - 2):
                horizontal[start.y] = stroke
    if not vertical:
        return
    mask = pymupdf.Rect(min(x for x, _, _ in vertical) - 0.5, min(y for _, y, _ in vertical) - 0.35,
                        max(x for x, _, _ in vertical) + 0.5, max(y for _, _, y in vertical) + 0.35)
    page.draw_rect(mask, color=None, fill=(1, 1, 1), overlay=True)
    for y, (color, width) in horizontal.items():
        if mask.y0 - width <= y <= mask.y1 + width:
            page.draw_line((mask.x0, y), (mask.x1, y), color=color, width=width, overlay=True)


def _safe_key(value: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    if not key:
        key = "field"
    if key[0].isdigit():
        key = f"field_{key}"
    return key


def _humanize(value: str) -> str:
    words = re.sub(r"[_\-.]+", " ", value).strip()
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)
    return " ".join(words.split()).capitalize() or "Form field"


def _semantic_key(field_name: str, label: str) -> str | None:
    handled, semantic = claim_semantic(field_name)
    if handled:
        return semantic
    normalized = _safe_key(f"{field_name} {label}")
    tokens = set(normalized.split("_"))
    unrelated_party = {"provider", "hospital", "garage", "surveyor", "third", "party", "witness", "employee", "emp", "nominee"}

    medical_keys = {
        "card_number": "card_number",
        "policyholder_first_name": "policyholder_first_name",
        "policyholder_last_name": "policyholder_last_name",
        "admitted_person_first_name": "patient_first_name",
        "admitted_person_last_name": "patient_last_name",
        "admitted_dob_day": "patient_dob_day",
        "admitted_dob_month": "patient_dob_month",
        "admitted_dob_year": "patient_dob_year",
        "admitted_age_years": "patient_age_years",
        "loss_treatment_event_admission_date": "admission_date",
        "provider_id": "provider_id", "provider_name": "provider_name",
        "provider_address": "provider_address", "provider_city": "provider_city",
        "provider_state": "provider_state", "provider_pin": "provider_pincode",
        "provisional_diagnosis": "provisional_diagnosis", "treatment_planned": "treatment_planned",
        "estimated_expenses": "estimated_expenses", "estimated_stay_days": "estimated_stay_days",
        "contact_details": "contact_details", "intimating_person_details": "intimating_person_details",
        "admitting_doctor_details": "admitting_doctor_details",
        "hospital_doctor_name_address_line_1": "hospital_doctor_name_address",
        "hospital_city": "provider_city", "hospital_pin": "provider_pincode",
        "medical_cost_breakdown": "medical_cost_breakdown",
        "hospitalization_days": "hospitalization_days", "ambulance_reimbursement": "ambulance_reimbursement",
    }
    if key := medical_keys.get(_safe_key(field_name)):
        return key

    if tokens & unrelated_party or "nominee" in tokens:
        return None
    # Multi-line widgets retain their original names. Populate only the first
    # line until there is an explicit second-line value, never duplicate it.
    if {"2", "3", "second", "third"} & tokens and tokens & {"address", "description"}:
        return None
    if "driver" in tokens and tokens & {"name", "dob", "birth", "address", "city", "pin", "pincode", "email", "telephone", "phone"}:
        for token, key in (("name", "driver_full_name"), ("dob", "driver_date_of_birth"),
                           ("birth", "driver_date_of_birth"), ("address", "driver_address"),
                           ("city", "driver_city"), ("pin", "driver_pincode"),
                           ("pincode", "driver_pincode"), ("email", "driver_email"),
                           ("telephone", "driver_phone_number"), ("phone", "driver_phone_number")):
            if token in tokens:
                return key
    if "insured" in tokens and "name" in tokens:
        return "insured_full_name"
    if "insured" in tokens and "address" in tokens:
        return "insured_address"
    if "city" in tokens:
        return "city"
    if "state" in tokens:
        return "state"
    if "cause" in tokens:
        return _safe_key(field_name) if _safe_key(field_name).startswith("cause_") else None
    if "description" in tokens and "accident" in tokens:
        return "accident_description"
    if {"accident", "time", "am", "pm"} <= tokens:
        return "accident_time_am_pm"
    for key in (
        "policy_number", "client_number", "vehicle_number", "engine_number", "chassis_number",
        "driving_license_number", "license_expiry_date", "license_issuing_authority",
        "current_odometer_reading", "accident_date", "accident_time", "accident_place",
        "number_of_occupants", "occupant_names", "estimated_repair_cost", "claimed_amount",
        "driver_relationship", "under_influence", "authorized_vehicle_type",
        "declaration_date", "declaration_place",
    ):
        words = normalized.replace("_", " ")
        if key in normalized or re.search(rf"\b(?:{LABELS[key]})\b", words, re.IGNORECASE):
            return key

    if {"aadhaar", "aadhar"} & tokens or "uid_number" in normalized:
        return "aadhaar_number"
    if "pan" in tokens and "company" not in tokens:
        return "pan_number"
    if "date_of_birth" in normalized or "birth_date" in normalized or "dob" in tokens:
        return "date_of_birth"
    if "gender" in tokens or "sex" in tokens:
        return "gender"
    if (
        ("pin" in tokens or "pincode" in tokens or "postcode" in tokens)
        and not (tokens & unrelated_party)
    ):
        return "pincode"
    if ("email" in tokens or "emailid" in tokens) and not (tokens & unrelated_party):
        return "email"
    if (
        ("mobile" in tokens or "telephone" in tokens or "phone" in tokens)
        and not (tokens & unrelated_party)
    ):
        return "phone_number"

    excluded_people = unrelated_party | {"nominee"}
    if "name" in tokens and not (tokens & excluded_people):
        if "first" in tokens or "given" in tokens:
            return "first_name"
        if "last" in tokens or "surname" in tokens:
            return "last_name"
        return "full_name"

    excluded_addresses = {"provider", "hospital", "garage", "surveyor"}
    if (
        "address" in tokens
        and not (tokens & excluded_addresses)
        and not ({"2", "3", "second", "third"} & tokens)
    ):
        return "address"
    return None


def _section_for(field_name: str) -> str:
    tokens = set(_safe_key(field_name).split("_"))
    if {"third", "party"} <= tokens or _safe_key(field_name) == "claim_notice_received":
        return "Third-party details"
    if "driver" in tokens or "licence" in tokens or "license" in tokens:
        return "Driver details"
    if tokens & {"incident", "accident", "loss", "theft"}:
        return "Incident details"
    if tokens & {"vehicle", "engine", "chassis", "odometer", "registration"}:
        return "Vehicle details"
    if tokens & {"policy", "claim"}:
        return "Policy and claim details"
    if tokens & {"hospital", "provider", "diagnosis", "treatment", "medical"}:
        return "Medical details"
    if tokens & {"insured", "policyholder", "claimant", "applicant", "patient"}:
        return "Personal details"
    if tokens & {"address", "city", "state", "pin", "pincode", "email", "phone", "mobile"}:
        return "Contact details"
    return "Other details"


def _choice_options(field: object) -> list[str]:
    raw_options = field.get("/Opt", []) if hasattr(field, "get") else []
    options: list[str] = []
    for item in raw_options or []:
        resolved = item.get_object() if hasattr(item, "get_object") else item
        if isinstance(resolved, (list, tuple)) and resolved:
            value = str(resolved[-1])
        else:
            value = str(resolved)
        if value and value not in options:
            options.append(value)
    return options


def _button_options(field: object) -> list[str]:
    options: list[str] = []
    candidates = [field]
    if hasattr(field, "get"):
        candidates.extend(field.get("/Kids", []) or [])
    for candidate in candidates:
        resolved = candidate.get_object() if hasattr(candidate, "get_object") else candidate
        if not hasattr(resolved, "get"):
            continue
        appearance = resolved.get("/AP")
        appearance = appearance.get_object() if hasattr(appearance, "get_object") else appearance
        normal = appearance.get("/N") if hasattr(appearance, "get") else None
        normal = normal.get_object() if hasattr(normal, "get_object") else normal
        if not hasattr(normal, "keys"):
            continue
        for key in normal:
            value = _plain_name(key)
            if value and value.lower() != "off" and value not in options:
                options.append(value)
    return options


def _address_layout(widget):
    comb = bool(widget.field_flags & (1 << 24))
    multiline = bool(widget.field_flags & (1 << 12))
    return AddressLineLayout(
        max_length=widget.text_maxlen or None,
        width=max(0, widget.rect.width - 3) if not comb and not multiline else None,
        comb=comb,
    )


def _prepare_boxed_values(values, widgets, schema):
    """Fit export text to comb widgets without changing reviewed source values."""
    definitions = {field.pdf_field_name: field for field in schema.fields}
    for group in address_groups(schema.fields):
        first = group[0]
        name = first.pdf_field_name
        if name not in values or not all(field.pdf_field_name in widgets for field in group):
            continue
        layouts = [field.address_line_layout or _address_layout(widgets[field.pdf_field_name]) for field in group]
        if address_line_fits(values[name], layouts[0]):
            continue
        available = 1
        for field in group[1:]:
            if values.get(field.pdf_field_name):
                break
            available += 1
        parts = split_address(values[name], layouts[:available])
        if not address_line_fits(parts[-1], layouts[available - 1]):
            message = (
                "Shorten the address or make space on the following lines."
                if available < len(group) else "Shorten the address to fit all available lines."
            )
            raise AcroFormError(f"{first.label} exceeds the available space. {message}", field_key=first.key)
        for field, part in zip(group[:available], parts, strict=True):
            if part or field.pdf_field_name in values:
                values[field.pdf_field_name] = part

    for name in list(values):
        widget = widgets.get(name)
        definition = definitions.get(name)
        if not widget or not definition or not widget.field_flags & (1 << 24):
            continue
        semantic = definition.semantic_key
        if semantic == "vehicle_number":
            values[name] = re.sub(r"[^A-Za-z0-9]", "", values[name]).upper()
        elif definition.address_line_layout or semantic in {"address", "insured_address", "driver_address"} or "address" in name.lower():
            values[name] = boxed_address_text(values[name])
        else:
            continue
        if widget.text_maxlen and len(values[name]) > widget.text_maxlen:
            raise AcroFormError(
                f"{definition.label} exceeds the available boxes. Shorten it before exporting.",
                field_key=definition.key,
            )


class PDFGenerationService:
    """Inspects uploaded AcroForms and fills the original PDF template."""

    def inspect_acroform(self, content: bytes, filename: str) -> AcroFormInspection:
        try:
            reader = PdfReader(BytesIO(content), strict=False)
            if reader.is_encrypted and reader.decrypt("") == 0:
                raise AcroFormError("Password-protected PDF forms are not supported.")
            raw_fields = reader.get_fields() or {}
        except AcroFormError:
            raise
        except Exception as exc:
            raise AcroFormError("The uploaded PDF could not be opened.") from exc

        if not raw_fields:
            raise AcroFormError(
                "This PDF has no AcroForm fields. Upload a fillable PDF form."
            )

        definitions: list[FormFieldDefinition] = []
        used_keys: set[str] = set()
        for pdf_name, field in raw_fields.items():
            # pypdf Field is a reduced view: /AP, /Opt and /MaxLen can be absent
            # even when the actual AcroForm object contains them.
            reference = getattr(field, "indirect_reference", None)
            original = reference.get_object() if reference else None
            if original is not None:
                field = original
            name = str(pdf_name).strip()
            if not name:
                continue
            field_type_code = _plain_name(field.get("/FT"))
            flags = int(field.get("/Ff", 0) or 0)
            read_only = bool(flags & 1)
            required = bool(flags & 2)
            image_kind = image_slot_kind(name, field_type_code) if field_type_code == "Sig" or (field_type_code == "Btn" and flags & (1 << 16)) else None

            if image_kind and not (field_type_code == "Sig" and field.get("/V")):
                field_type = "image"
                options = []
                read_only = True
            elif field_type_code == "Tx":
                field_type = "textarea" if flags & (1 << 12) else "text"
                options: list[str] = []
            elif field_type_code == "Ch":
                field_type = "select"
                options = _choice_options(field)
            elif field_type_code == "Btn":
                if flags & (1 << 16):
                    continue
                field_type = "radio" if flags & (1 << 15) else "checkbox"
                options = _button_options(field)
            else:
                # Signatures and unknown controls are not safe to populate as text.
                continue

            tooltip = str(field.get("/TU") or field.get("/TM") or "").strip()
            label = tooltip or _humanize(name)
            semantic_key = image_kind if field_type == "image" else _semantic_key(name, label)
            if semantic_key and (semantic_key.endswith(("_date", "date_of_birth")) or re.fullmatch(r"bill_\d+_date", semantic_key)) and field_type == "text":
                field_type = "date"
            elif semantic_key == "email" and field_type == "text":
                field_type = "email"

            key = _safe_key(name)
            base_key = key
            suffix = 2
            while key in used_keys:
                key = f"{base_key}_{suffix}"
                suffix += 1
            used_keys.add(key)

            max_length = field.get("/MaxLen")
            definitions.append(
                FormFieldDefinition(
                    key=key,
                    label=label,
                    section=claim_section(name) or _section_for(name),
                    field_type=field_type,
                    required=required,
                    aliases=[name, label],
                    semantic_key=semantic_key,
                    pdf_field_name=name,
                    options=options,
                    read_only=read_only,
                    max_length=int(max_length) if max_length is not None else None,
                )
            )

        if not definitions:
            raise AcroFormError(
                "The PDF contains no supported text, choice, checkbox, or radio fields."
            )

        grouped_address_fields = {
            field.pdf_field_name: field for group in address_groups(definitions) for field in group
        }
        address_fields = {field.pdf_field_name: field for field in definitions if is_address_field(field)}
        address_fields.update(grouped_address_fields)
        if address_fields:
            with pymupdf.open(stream=content, filetype="pdf") as document:
                for page in document:
                    for widget in page.widgets() or []:
                        if field := address_fields.get(widget.field_name):
                            layout = _address_layout(widget)
                            if current := field.address_line_layout:
                                lengths = [size for size in (current.max_length, layout.max_length) if size is not None]
                                widths = [size for size in (current.width, layout.width) if size is not None]
                                layout.max_length = min(lengths, default=None)
                                layout.width = min(widths, default=None)
                                layout.comb = current.comb and layout.comb
                            field.address_line_layout = layout
                            # The UI accepts complete pasted addresses and exposes any overflow.
                            if widget.field_name in grouped_address_fields:
                                field.max_length = None
        for definition in definitions:
            if definition.semantic_key == "vehicle_number":
                definition.max_length = None
            # Some printed templates provide only 12 boxes for modern 19-digit
            # policy numbers. Preserve the number using proportional text at export.
            if (definition.semantic_key or "").endswith("policy_number"):
                definition.max_length = None

        digest = hashlib.sha256(content).hexdigest()[:12]
        title = _humanize(Path(filename).stem)
        schema = FormSchema(
            id=f"uploaded_{digest}",
            title=title,
            description=f"AcroForm schema discovered locally from {filename}",
            fields=definitions,
        )
        return AcroFormInspection(
            schema=schema,
            page_count=len(reader.pages),
            field_count=len(definitions),
        )

    def fill_acroform(
        self, content: bytes, schema: FormSchema, form: FormState,
        image_assets: dict[str, bytes] | None = None,
    ) -> bytes:
        def export_value(definition):
            value = form.fields[definition.key].value
            if (definition.field_type == "date" and "DDMMYYYY" in definition.label.upper()
                    and re.fullmatch(r"\d{2}[/-]\d{2}[/-]\d{4}", value)):
                return re.sub(r"\D", "", value)
            return value

        values = {
            definition.pdf_field_name: export_value(definition)
            for definition in schema.fields
            if definition.pdf_field_name
            and not definition.read_only
            and definition.key in form.fields
        }
        try:
            document = pymupdf.open(stream=content, filetype="pdf")
        except Exception as exc:
            raise AcroFormError("The stored form template could not be reopened.") from exc

        updated_fields: set[str] = set()
        try:
            pages = list(document)
            groups = {}
            for page in pages:
                for widget in page.widgets() or []:
                    groups.setdefault(widget.field_name, []).append(widget)
            widget_map = {name: widgets[0] for name, widgets in groups.items()}
            definitions = {definition.pdf_field_name: definition for definition in schema.fields}
            _prepare_boxed_values(values, widget_map, schema)
            buttons = set()
            for page in pages:
                widgets = list(page.widgets() or [])
                amount_widgets = [widget for widget in widgets if widget.field_name in values
                                  and re.fullmatch(r"bill_\d+_amount", definitions[widget.field_name].semantic_key or "")]
                _clear_bill_amount_grid(page, amount_widgets)
                for widget in widgets:
                    name = widget.field_name
                    if name not in values:
                        continue
                    value = values[name]
                    if widget.field_type in {
                        pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
                        pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON,
                    }:
                        if name not in buttons:
                            _set_button_group(document, groups[name], value, definitions[name])
                            buttons.add(name)
                        updated_fields.add(name)
                        continue
                    else:
                        definition = definitions[name]
                        if re.fullmatch(r"bill_\d+_amount", definition.semantic_key or ""):
                            document.xref_set_key(widget.xref, "Q", "2")
                        number_boxes = []
                        if definition.field_type == "date" and re.fullmatch(r"\d{2}/\d{2}/\d{4}", value):
                            number_boxes = _number_boxes(page, widget)
                            if number_boxes:
                                day, month, year = value.split("/")
                                value = day + month + (year if len(number_boxes) == 8 else year[-2:])
                        elif definition.semantic_key in {"admission_time", "discharge_time"} and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                            number_boxes = _number_boxes(page, widget, counts=(4,))
                            if number_boxes:
                                value = value.replace(":", "")
                        if number_boxes:
                            widget.field_flags |= 1 << 24
                            widget.text_maxlen = len(number_boxes)
                        if value and widget.text_maxlen and len(value) > widget.text_maxlen:
                            if (definition.semantic_key or "").endswith("policy_number"):
                                widget.field_flags &= ~(1 << 24)
                                widget.text_maxlen = 0
                                # A modern policy number can exceed the printed
                                # boxes. Replace that small grid with one clear
                                # editable text area in the filled copy only.
                                page.draw_rect(widget.rect, color=(0.6, 0.6, 0.6), fill=(1, 1, 1), width=0.3)
                            else:
                                raise AcroFormError(
                                    f"{definition.label} exceeds the available boxes. Shorten it before exporting.",
                                    field_key=definition.key,
                                )
                        widget.field_value = value
                        # Long bill identifiers and issuer names must remain legible
                        # inside the original table cells, without dropping text.
                        if value and not widget.field_flags & (1 << 24) and not widget.field_flags & (1 << 12):
                            font = pymupdf.Font("helv")
                            size = min(widget.text_fontsize or 9, max(5, widget.rect.height - 3))
                            width = font.text_length(value, fontsize=size)
                            if width > widget.rect.width - 3:
                                size *= (widget.rect.width - 3) / width
                            if size < 4:
                                raise AcroFormError(
                                    f"{definition.label} is too long to display legibly. Shorten it before exporting.",
                                    field_key=definition.key,
                                )
                            widget.text_fontsize = size
                        if name in {"provisional_diagnosis", "treatment_planned", "medical_cost_breakdown",
                                    "intimating_person_details", "admitting_doctor_details"}:
                            # Fit complete medical narratives into the template's short rows.
                            font = pymupdf.Font("helv")
                            size = min(widget.text_fontsize or 9, 9)
                            while size > 5:
                                lines, width = 1, 0.0
                                for word in value.split():
                                    word_width = font.text_length(word + " ", fontsize=size)
                                    if width and width + word_width > widget.rect.width - 4:
                                        lines += 1
                                        width = 0.0
                                    width += word_width
                                if lines * size * 1.3 + 4 <= widget.rect.height:
                                    break
                                size -= 0.5
                            widget.text_fontsize = size
                    widget.update()
                    if number_boxes:
                        _number_box_appearance(document, page, widget, number_boxes, value)
                    updated_fields.add(name)

            missing = sorted(set(values) - updated_fields)
            if missing:
                raise AcroFormError(
                    "Some form fields could not be located in the PDF: "
                    + ", ".join(missing[:5])
                )
            fill_image_slots(document, schema, form, image_assets or {})
            output = BytesIO()
            document.save(output, garbage=4, deflate=True)
            return output.getvalue()
        except AcroFormError:
            raise
        except Exception as exc:
            raise AcroFormError("The AcroForm could not be filled.") from exc
        finally:
            document.close()

    def generate(self, schema: FormSchema, form: FormState) -> bytes:
        """Legacy fallback for the old preset-schema API."""
        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        navy = (0.07, 0.15, 0.24)
        teal = (0.02, 0.55, 0.49)
        page.draw_rect((0, 0, 595, 90), color=navy, fill=navy)
        page.insert_text((42, 42), "DOCUVOICE", fontsize=11, color=(0.75, 0.95, 0.91))
        page.insert_text((42, 70), schema.title, fontsize=19, color=(1, 1, 1))

        y = 120
        current_section = None
        for definition in schema.fields:
            if definition.section != current_section:
                current_section = definition.section
                if y > 735:
                    page = document.new_page(width=595, height=842)
                    y = 55
                page.insert_text((42, y), current_section.upper(), fontsize=9, color=teal)
                y += 23
            value = form.fields[definition.key].value or "Not provided"
            page.insert_text((42, y), definition.label, fontsize=8, color=(0.35, 0.4, 0.45))
            page.insert_textbox((190, y - 10, 550, y + 22), value, fontsize=10, color=navy)
            page.draw_line((42, y + 16), (550, y + 16), color=(0.88, 0.9, 0.91), width=0.5)
            y += 36
            if y > 780:
                page = document.new_page(width=595, height=842)
                y = 55
                current_section = None

        output = BytesIO()
        document.save(output)
        document.close()
        return output.getvalue()
