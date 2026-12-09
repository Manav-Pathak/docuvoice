from io import BytesIO

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

import backend.app as app_module
from backend.services.image_assets import image_upload_kind
from backend.state import session_store


def image_bytes(color="blue"):
    buffer = BytesIO()
    Image.new("RGB", (40, 60), color).save(buffer, format="PNG")
    return buffer.getvalue()


def asset_template():
    doc = pymupdf.open()
    for page_number in range(2):
        page = doc.new_page()
        if page_number == 0:
            widgets = [("insured_name", pymupdf.PDF_WIDGET_TYPE_TEXT, (40, 40, 240, 60)),
                       ("Passport Size Picture", pymupdf.PDF_WIDGET_TYPE_BUTTON, (40, 90, 140, 210)),
                       ("Declaration - Signature of Insured / Claimant", pymupdf.PDF_WIDGET_TYPE_SIGNATURE, (40, 240, 220, 280))]
        else:
            widgets = [("Satisfaction Note - Signature of Insured / Claimant", pymupdf.PDF_WIDGET_TYPE_SIGNATURE, (40, 40, 220, 80)),
                       ("Part B - Declaration by Hospital - Signature of Hospital Authority", pymupdf.PDF_WIDGET_TYPE_SIGNATURE, (40, 120, 220, 160)),
                       ("Institution Stamp", pymupdf.PDF_WIDGET_TYPE_BUTTON, (40, 180, 220, 240))]
        for name, kind, rect in widgets:
            widget = pymupdf.Widget()
            widget.field_name, widget.field_type, widget.rect = name, kind, pymupdf.Rect(rect)
            page.add_widget(widget)
    return doc.tobytes()


@pytest.mark.parametrize("filename,expected", [
    ("Manav pic new.jpg", "portrait_image"), ("MANAV_SIGNATURE.PNG", "signature_image"),
    ("Manav pic.jpeg", "portrait_image"), ("PAN card.jpg", None),
    ("Manav Signature.pdf", None), ("Someone Signature.jpg", None),
])
def test_only_named_photo_and_signature_are_identified(filename, expected):
    assert image_upload_kind(filename) == expected


def test_document_upload_maps_and_embeds_images_without_ocr_or_extra_options(monkeypatch):
    def no_ocr(*args, **kwargs):
        raise AssertionError("Named image assets must not go through OCR")
    monkeypatch.setattr(app_module.ocr_service, "extract", no_ocr)
    with TestClient(app_module.app) as client:
        session_id = client.post("/api/sessions").json()["id"]
        for filename in ["Manav pic new.jpg", "Manav Signature.jpg"]:
            response = client.post(f"/api/sessions/{session_id}/documents",
                files={"file": (filename, image_bytes(), "image/jpeg")})
            assert response.status_code == 200
            assert response.json()["documents"][-1]["extraction_method"] == "filename_match"
            assert response.json()["documents"][-1]["raw_text"] == ""
        uploaded = client.post(f"/api/sessions/{session_id}/form-template",
            files={"file": ("synthetic-sbi.pdf", asset_template(), "application/pdf")}).json()
        image_fields = [f for f in uploaded["form_schema"]["fields"] if f["field_type"] == "image"]
        assert len(image_fields) == 3  # photo and two applicant signatures
        assert all(f["read_only"] for f in image_fields)
        assert all(uploaded["form"]["fields"][f["key"]]["source"] == "document" for f in image_fields)
        assert len(session_store.get_image_assets(session_id)) == 2
        assert "content" not in client.get(f"/api/sessions/{session_id}").json()
        client.patch(f"/api/sessions/{session_id}/fields/insured_name", json={"value": "Demo Person"})
        exported = client.get(f"/api/sessions/{session_id}/export")
        assert exported.status_code == 200
        fields = PdfReader(BytesIO(exported.content)).get_fields()
        assert fields["insured_name"]["/V"] == "Demo Person"
        assert len(fields) == 6  # retain every original field including image widgets
        with pymupdf.open(stream=exported.content, filetype="pdf") as doc:
            assert len(doc) == 2
            embedded = 0
            for page in doc:
                rendered = page.get_pixmap()
                for widget in page.widgets() or []:
                    appearance_type, appearance_ref = doc.xref_get_key(widget.xref, "AP/N")
                    if appearance_type != "xref":
                        continue
                    appearance = int(appearance_ref.split()[0])
                    if b"/Asset Do" in doc.xref_stream(appearance):
                        embedded += 1
                        center = widget.rect.tl + (widget.rect.br - widget.rect.tl) / 2
                        red, green, blue = rendered.pixel(int(center.x), int(center.y))[:3]
                        assert blue > 200 and red < 30 and green < 30
                        assert "Hospital" not in widget.field_name
                        assert "Institution" not in widget.field_name
                        if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                            assert doc.xref_get_key(widget.xref, "V")[0] == "null"
            assert embedded == 3


def test_late_upload_replacement_invalid_image_and_session_isolation(monkeypatch):
    monkeypatch.setattr(app_module.ocr_service, "extract", lambda *args: pytest.fail("Unexpected OCR"))
    with TestClient(app_module.app) as client:
        session_id = client.post("/api/sessions").json()["id"]
        other_id = client.post("/api/sessions").json()["id"]
        client.post(f"/api/sessions/{session_id}/form-template",
            files={"file": ("test.pdf", asset_template(), "application/pdf")})
        for color in ["red", "blue"]:
            response = client.post(f"/api/sessions/{session_id}/documents",
                files={"file": ("Manav pic new.jpg", image_bytes(color), "image/jpeg")})
            assert response.status_code == 200
        state = response.json()
        assert len(state["documents"]) == 1
        photo = next(f for f in state["form_schema"]["fields"] if f["semantic_key"] == "portrait_image")
        assert state["form"]["fields"][photo["key"]]["source_document_id"] == state["documents"][0]["id"]
        assert len(session_store.get_image_assets(session_id)) == 1
        assert session_store.get_image_assets(other_id) == {}
        invalid = client.post(f"/api/sessions/{session_id}/documents",
            files={"file": ("Manav Signature.jpg", b"not an image", "image/jpeg")})
        assert invalid.status_code == 422
        assert client.get(f"/api/sessions/{session_id}").json() == state
