"""Synthetic cases only: no personal source files or identifiers in fixtures."""
from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from backend.models import (
    FormFieldDefinition,
    FormSchema,
    FormState,
    FormValue,
    OCRFragment,
)
from backend.services.extraction import LocalDocumentExtractor
from backend.services.forms import FormSchemaService
from backend.services.ocr import OCRResult
from backend.services.pdf import PDFGenerationService, _semantic_key
from backend.services.validation import validate_form


def fragment(text, x, y, width=80):
    return OCRFragment(text=text, page=1, bbox=[x, y, x + width, y + 10], region_id="synthetic")


def extract(text, fragments=None):
    return LocalDocumentExtractor().process(OCRResult(text, fragments or [], "test"), "synthetic.pdf", "application/pdf")


def billing(patient="Demo Patient"):
    fs = [fragment("Demo Medical Centre", 10, 0), fragment("12 Main Road, Mumbai 400056", 10, 15),
          fragment("HOSPITAL BILLING STATEMENT", 10, 35),
          fragment(f"Patient: {patient} | 40 years | Female", 10, 55),
          fragment("Admission: 21/11/2026", 10, 70), fragment("Discharge: 24/11/2026", 10, 85),
          fragment("Hospitalisation Expenses", 10, 110), fragment("1,500.00", 420, 110),
          fragment("Non-Medical Expenses: 0.00", 10, 125), fragment("TOTAL EXPENSES: 1,500.00", 10, 140),
          fragment("Bill No.", 55, 180), fragment("Date", 150, 180), fragment("Issued By", 230, 180),
          fragment("Towards", 330, 180), fragment("Amount (INR)", 440, 180),
          fragment("DMC/001", 55, 210), fragment("24/11/2026", 150, 210), fragment("Demo Patient", 230, 210),
          fragment("Transport", 230, 222), fragment("Hospital charges", 330, 210), fragment("1,500.00", 450, 210)]
    return extract("\n".join(f.text for f in fs[::-1]), fs[::-1])


def schema_for(*names):
    return FormSchema(id="test", title="Test", description="Test", fields=[
        FormFieldDefinition(key=f"field_{i}", label=name, section="Test", semantic_key=_semantic_key(name, name))
        for i, name in enumerate(names)])


def test_billing_rows_use_coordinates_and_preserve_wrapped_issuer_and_zero():
    doc = billing()
    assert doc.document_type == "hospital_billing"
    assert doc.fields["hospitalisation_expenses"].normalized_value == "1500.00"
    assert doc.fields["non_medical_expenses"].normalized_value == "0.00"
    assert doc.fields["bill_1_issuer"].value == "Demo Patient Transport"
    assert doc.fields["bill_1_number"].value == "DMC/001"
    assert doc.fields["bill_1_amount"].normalized_value == "1500.00"
    assert doc.fields["discharge_date"].normalized_value == "24/11/2026"
    assert "claimed_amount" not in doc.fields
    assert "medical_claimed_amount" not in doc.fields


def test_optima_and_sbi_use_roles_instead_of_broad_name_and_accident_substrings():
    assert _semantic_key("Part A - Details of Insured Person Hospitalised - Name", "") == "patient_full_name"
    assert _semantic_key("Part A - Details of Bills Enclosed - Row 9 - Amount (Rs)", "") == "bill_9_amount"
    assert _semantic_key("Witness Details if any - Row 1 - Name", "") is None
    assert _semantic_key("Direct Fund Transfer/EFT Mandate Form - State", "") == "bank_state"
    assert _semantic_key("Vehicle Details - Class of vehicle", "") == "vehicle_class"
    assert _semantic_key("Details of Driver at the Material Time of Accident - License Type", "") == "license_type"
    assert _semantic_key("Part A - Claim Documents Submitted Check List - Hospital Main Bill", "") is None
    assert _semantic_key("KYC Application Form - Details of Related Person - Name - First Name", "") is None


def test_personal_field_choices_include_all_addresses_and_pans_with_sources():
    docs = [extract("Name: First Person\nAddress: 101 First Street, Mumbai 400001\nABCDE1234F"),
            extract("Name: Second Person\nAddress: 202 Second Street, Pune 411001\nBCDEF1234G")]
    docs[0].filename, docs[1].filename = "first.pdf", "second.pdf"
    for doc in docs:
        for field in doc.fields.values():
            field.evidence[0].document_name = doc.filename
    schema = schema_for(
        "Part A - Details of Primary Insured - Address - Line 1",
        "Part A - Details of Insured Person Hospitalised - Address - Line 1",
        "Part A - Details of Primary Insured's Bank Account - PAN",
    )
    form = FormSchemaService(Path("unused")).populate(schema, docs)
    for key in ("field_0", "field_1", "field_2"):
        assert form.fields[key].source == "conflict"
        assert {option.evidence[0].document_name for option in form.fields[key].options} == {"first.pdf", "second.pdf"}
    assert {option.value for option in form.fields["field_2"].options} == {"ABCDE1234F", "BCDEF1234G"}


def test_page_seven_defaults_fill_an_address_and_leave_remarks_empty_without_documents():
    names = [
        "KYC Application Form - Correspondence / Local Address Details - Same as Current / Permanent / Overseas Address details",
        "KYC Application Form - Correspondence / Local Address - Line 1",
        "KYC Application Form - Contact Details - Email ID",
        "KYC Application Form - Remarks - Line 1",
    ]
    schema = schema_for(*names)
    for field, name in zip(schema.fields, names, strict=True):
        field.pdf_field_name = name
    schema.fields[0].field_type = "checkbox"
    schema.fields[0].options = ["Yes"]
    service = FormSchemaService(Path("unused"))
    form = service.populate(schema, [])
    assert not form.fields["field_0"].value
    assert form.fields["field_1"].value == "Flat 8, Palm Court"
    assert form.fields["field_2"].value == "contact@example.invalid"
    assert not form.fields["field_3"].value
    form.fields["field_1"] = FormValue(user_edited=True)
    assert not service.populate(schema, [], existing=form).fields["field_1"].value


def test_kyc_shortens_matching_document_addresses_and_leaves_jurisdiction_blank():
    template = next(Path("backend/forms").glob("myoptima*.pdf"))
    pdf = PDFGenerationService()
    content = template.read_bytes()
    schema = pdf.inspect_acroform(content, template.name).schema
    address = "Flat No. 99, Example Building, Gokhale Road, Dahanukar Wadi, Kandivali West, Mumbai 400067"
    doc = extract(f"Name: Sample Person\nAddress: {address}")
    service = FormSchemaService(Path("unused"))
    form = service.populate(schema, [doc])
    for section in ("current_permanent_overseas_address", "correspondence_local_address"):
        key = f"kyc_application_form_{section}_line_1"
        assert form.fields[key].value == "Dahanukar Wadi, Kandivali West, Mumbai 400067"
        assert form.fields[key].options[0].evidence
        assert not form.fields[key.removesuffix("1") + "2"].value
    jurisdiction = [
        key for key in form.fields if key.startswith("kyc_application_form_address_in_the_jurisdiction_")
    ]
    assert jurisdiction and all(not form.fields[key].value for key in jurisdiction)
    assert doc.fields["address"].normalized_value == address
    assert pdf.fill_acroform(content, schema, form).startswith(b"%PDF")


def test_main_kyc_uid_uses_uploaded_aadhaar_and_checks_proof():
    schema = schema_for(
        "KYC Application Form - Proof of Identity (PoI) - UID (Aadhaar)",
        "KYC Application Form - Proof of Identity (PoI) - E - UID (Aadhaar)",
        "KYC Application Form - Proof of Identity of Related Person - UID (Aadhaar)",
    )
    schema.fields[1].field_type = "checkbox"
    schema.fields[1].options = ["Yes"]
    doc = extract("AADHAAR\nName: First Person\n9999 9999 0019")
    service = FormSchemaService(Path("unused"))
    fields = service.populate(schema, [doc]).fields
    assert fields["field_0"].value == "999999990019"
    assert fields["field_1"].value == "Yes"
    assert fields["field_2"].value == ""
    fields["field_0"].value = ""
    service.sync_kyc_aadhaar(schema, fields)
    assert fields["field_1"].value == ""


def test_patient_selection_remaps_source_fields_and_preserves_deliberate_edits():
    docs = [billing("Demo Patient"), billing("Another Patient")]
    docs[1].fields["admission_date"].normalized_value = "20/11/2026"
    schema = schema_for("Part A - Details of Insured Person Hospitalised - Name",
                        "Part A - Details of Hospitalisation - Date of admission",
                        "Part A - Details of Claim - Hospitalisation Expenses")
    service = FormSchemaService(Path("unused"))
    form = service.populate(schema, docs)
    assert form.fields["field_0"].source == "conflict"
    assert form.fields["field_1"].value == ""
    assert form.fields["field_2"].value == ""
    assert any(issue.code == "select_patient" for issue in validate_form(schema, form, docs))
    form.fields["field_0"] = FormValue(value="Demo Patient", source="user")
    selected = service.populate(schema, docs, existing=form)
    assert selected.fields["field_1"].value == "21/11/2026"
    assert selected.fields["field_2"].value == "1500.00"
    selected.fields["field_0"].value = "Another Patient"
    selected.fields["field_2"] = FormValue(value="1234.00", source="user")
    switched = service.populate(schema, docs, existing=selected)
    assert switched.fields["field_1"].value == "20/11/2026"
    assert switched.fields["field_2"].value == "1234.00"


def test_optima_uses_billing_patient_and_discharge_evidence_with_abbreviated_policy_name():
    doc = billing("Demo Patient")
    discharge = extract("""Discharge Summary and Hospital Claim Information
Patient name: Demo Patient
Hospital name and ID: Demo Medical Centre / HX-123
Treating doctor: Dr. Review Person
Admission date and time: 21/11/2026 at 09:40 AM
Discharge date and time: 24/11/2026 at 04:20 PM
Primary diagnosis: A09 - Primary diagnosis description
Total claimed amount: INR 1,500.00
""")
    policy = extract("HEALTH INSURANCE POLICY")
    patient = doc.fields["patient_full_name"]
    policy.fields["insured_member_1_full_name"] = patient.model_copy(update={"normalized_value": "Demo Middle Patient"})
    policy.fields["insured_member_2_full_name"] = patient.model_copy(update={"normalized_value": "Another Patient"})
    schema = schema_for(
        "Part A - Details of Insured Person Hospitalised - Name",
        "Part A - Details of Bills Enclosed - Row 1 - Bill No",
        "Part B - Details of Patient Admitted - Time of Discharge",
        "Part B - Details of Hospital - Name of the treating Doctor",
        "Part B - Details of Patient Admitted - Total Claimed Amount",
        "Part B - Details of Ailments Diagnosed (Primary) - FIR No",
    )
    service = FormSchemaService(Path("unused"))
    docs = [policy, doc, discharge]
    form = service.populate(schema, docs)
    assert [field.value for field in form.fields.values()] == [
        "Demo Patient", "DMC/001", "16:20", "Dr. Review Person", "1500.00", "",
    ]
    assert not validate_form(schema, form, docs)

    form.fields["field_0"] = FormValue(value="Demo Middle Patient", source="user")
    assert service.populate(schema, docs, existing=form).fields["field_1"].value == "DMC/001"
    form.fields["field_0"].value = "Another Patient"
    held_bill = service.populate(schema, docs, existing=form).fields["field_1"]
    assert held_bill.value == ""
    assert "different patient" in held_bill.mapping_note


def test_merged_policy_table_cells_keep_members_separate():
    fs = [fragment("Health insurance policy", 20, 0), fragment("Insured Person's", 20, 40),
          fragment("Alpha Person", 20, 70, 60), fragment("Self", 80, 70, 20),
          fragment("Male", 120, 70, 20), fragment("03/04/1980Nominee Name", 150, 70),
          fragment("Beta Person", 20, 100, 60), fragment("Spouse", 80, 100, 25),
          fragment("Female05/06/1982", 120, 100),
          fragment("Gamma Person", 20, 130, 60), fragment("Son", 80, 130, 25),
          fragment("Male", 120, 130, 20), fragment("07/08/2003", 150, 130)]
    doc = extract("\n".join(f.text for f in fs), fs[::-1])
    assert doc.fields["insured_member_1_full_name"].value == "Alpha Person"
    assert doc.fields["insured_member_2_date_of_birth"].normalized_value == "05/06/1982"
    assert doc.fields["insured_member_3_relationship"].normalized_value == "Child"


def button_template():
    doc = pymupdf.open()
    page = doc.new_page()
    for i, name in enumerate(["radio_a", "radio_b", "consent"]):
        widget = pymupdf.Widget()
        widget.field_name = name
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_CHECKBOX
        widget.rect = pymupdf.Rect(40 + i * 30, 40, 55 + i * 30, 55)
        page.add_widget(widget)
    writer = PdfWriter()
    writer.clone_document_from_reader(PdfReader(BytesIO(doc.tobytes())))
    controls = writer.root_object["/AcroForm"]["/Fields"]
    parent = DictionaryObject({NameObject("/FT"): NameObject("/Btn"), NameObject("/T"): TextStringObject("Room"),
        NameObject("/Ff"): NumberObject(1 << 15), NameObject("/Kids"): ArrayObject(controls[:2]), NameObject("/V"): NameObject("/Off")})
    parent_ref = writer._add_object(parent)
    for ref, label in zip(controls[:2], ["Single Occupancy", "Twin Sharing"], strict=True):
        child = ref.get_object()
        child[NameObject("/Parent")] = parent_ref
        child.pop("/T")
        normal = child["/AP"]["/N"]
        normal[NameObject("/" + label)] = normal.pop("/Yes")
    writer.root_object["/AcroForm"][NameObject("/Fields")] = ArrayObject([parent_ref, controls[2]])
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_radio_choices_spaces_checkbox_and_clear_survive_canonical_and_widget_roundtrip():
    content = button_template()
    service = PDFGenerationService()
    schema = service.inspect_acroform(content, "test.pdf").schema
    radio = next(f for f in schema.fields if f.field_type == "radio")
    check = next(f for f in schema.fields if f.field_type == "checkbox")
    assert radio.options == ["Single Occupancy", "Twin Sharing"]
    assert check.options == ["Yes"]
    for choice in [*radio.options, ""]:
        form = FormState(schema_id=schema.id, title=schema.title,
                         fields={radio.key: FormValue(value=choice), check.key: FormValue(value="Yes" if choice else "")})
        result = service.fill_acroform(content, schema, form)
        fields = PdfReader(BytesIO(result)).get_fields()
        assert fields["Room"]["/V"] == "/" + (choice or "Off")
        assert fields["consent"]["/V"] == ("/Yes" if choice else "/Off")
        content = result


def test_full_policy_number_is_preserved_even_if_template_has_twelve_boxes():
    doc = pymupdf.open()
    page = doc.new_page()
    widget = pymupdf.Widget()
    widget.field_name = "Part A - Details of Primary Insured - Policy No"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_flags = 1 << 24
    widget.text_maxlen = 12
    widget.rect = pymupdf.Rect(40, 40, 170, 55)
    page.add_widget(widget)
    service = PDFGenerationService()
    schema = service.inspect_acroform(doc.tobytes(), "test.pdf").schema
    assert schema.fields[0].max_length is None
    value = "1234567890123456789"
    form = FormState(schema_id=schema.id, title=schema.title, fields={schema.fields[0].key: FormValue(value=value)})
    result = service.fill_acroform(doc.tobytes(), schema, form)
    assert PdfReader(BytesIO(result)).get_fields()[widget.field_name]["/V"] == value


def test_api_patient_edit_synchronizes_repeated_name_widgets_and_clear_stays_cleared():
    from backend.app import update_field
    from backend.models import UpdateFieldRequest
    from backend.state import session_store

    docs = [billing("Demo Patient"), billing("Another Patient")]
    schema = schema_for("Part A - Details of Insured Person Hospitalised - Name",
                        "Part B - Details of Patient Admitted - Name of the patient",
                        "Part A - Details of Hospitalisation - Date of admission")
    form = FormSchemaService(Path("unused")).populate(schema, docs)
    state = session_store.create()
    session_store.select_local_schema(state.id, schema, form)
    session_store.mutate(state.id, lambda state: setattr(state, "documents", docs))
    changed = update_field(state.id, "field_0", UpdateFieldRequest(value="Demo Patient"))
    assert changed.form.fields["field_1"].value == "Demo Patient"
    changed = update_field(state.id, "field_1", UpdateFieldRequest(value="Another Patient"))
    assert changed.form.fields["field_0"].value == "Another Patient"
    assert changed.form.fields["field_2"].value == "21/11/2026"
    cleared = update_field(state.id, "field_2", UpdateFieldRequest(value=""))
    refreshed = FormSchemaService(Path("unused")).populate(schema, docs, existing=cleared.form)
    assert refreshed.fields["field_2"].value == ""


def test_medical_expenses_do_not_fill_sbi_settlement_or_bank_and_total_disagreement_is_visible():
    doc = billing()
    doc.fields["total_medical_expenses"].normalized_value = "1600.00"
    schema = schema_for("Part A - Details of Insured Person Hospitalised - Name",
                        "Part A - Details of Claim - Hospitalisation Expenses",
                        "Satisfaction Note - Claim amount - Rs",
                        "Direct Fund Transfer/EFT Mandate Form - Payee Account No")
    form = FormSchemaService(Path("unused")).populate(schema, [doc])
    assert form.fields["field_1"].value == "1500.00"
    assert form.fields["field_2"].value == ""
    assert form.fields["field_3"].value == ""
    assert any(issue.code == "bill_total_mismatch" for issue in validate_form(schema, form, [doc]))


@pytest.mark.parametrize("count,expected", [(6, "050826"), (8, "05082026")])
def test_dates_are_written_and_rendered_in_printed_boxes_with_group_gaps(count, expected):
    doc = pymupdf.open()
    page = doc.new_page()
    boxes = []
    x = 40
    for index in range(count):
        if index in {2, 4}:
            x += 7
        box = pymupdf.Rect(x, 40, x + 10, 52)
        boxes.append(box)
        page.draw_rect(box)
        x += 10
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = "Part A - Details of Hospitalisation - Date of admission"
    widget.rect = pymupdf.Rect(40, 40, x, 52)
    page.add_widget(widget)
    service = PDFGenerationService()
    schema = service.inspect_acroform(doc.tobytes(), "test.pdf").schema
    form = FormState(schema_id=schema.id, title=schema.title, fields={schema.fields[0].key: FormValue(value="05/08/2026")})
    result = service.fill_acroform(doc.tobytes(), schema, form)
    assert PdfReader(BytesIO(result)).get_fields()[widget.field_name]["/V"] == expected
    with pymupdf.open(stream=result, filetype="pdf") as filled:
        chars = [char for block in filled[0].get_text("rawdict")["blocks"] for line in block.get("lines", [])
                 for span in line["spans"] for char in span["chars"] if char["c"].isdigit()]
        assert "".join(char["c"] for char in chars) == expected
        for char, box in zip(chars, boxes, strict=True):
            assert abs((char["bbox"][0] + char["bbox"][2]) / 2 - (box.x0 + box.x1) / 2) < 0.1
