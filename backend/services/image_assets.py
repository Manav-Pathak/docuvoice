"""Filename-only identification of the demo portrait and signature uploads."""
from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pymupdf
from PIL import Image, UnidentifiedImageError

from backend.models import ExtractedField, FieldEvidence, ProcessedDocument


def image_upload_kind(filename: str) -> str | None:
    basename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if Path(basename).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        return None
    stem = re.sub(r"[^a-z0-9]+", " ", Path(basename).stem.lower()).strip()
    return {"manav pic new": "portrait_image", "manav pic": "portrait_image",
            "manav signature": "signature_image"}.get(stem)


def process_image_upload(content: bytes, filename: str, media_type: str, kind: str) -> ProcessedDocument:
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError("The photo/signature file is not a readable image.") from exc
    document_id = str(uuid4())
    evidence = FieldEvidence(document_id=document_id, document_name=filename, raw_value=filename,
                             extraction_method="filename_match")
    return ProcessedDocument(id=document_id, filename=filename, media_type=media_type,
        document_type=kind, extraction_method="filename_match", raw_text="",
        fields={kind: ExtractedField(key=kind, value=filename, normalized_value=filename, evidence=[evidence])})


def image_slot_kind(name: str, field_type: str) -> str | None:
    key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if field_type == "Btn" and (key == "passport_size_picture" or key.endswith("_photo")):
        return "portrait_image"
    if field_type not in {"Sig", "Btn"}:
        return None
    if any(word in key for word in ("hospital", "employee", "office", "institution", "witness")):
        return None
    if "signature" in key and ("insured" in key or "applicant" in key or key == "kyc_application_form_signature_thumb_impression"):
        return "signature_image"
    return None


def fill_image_slots(document, schema, form, assets: dict[str, bytes]):
    slots = []
    for definition in schema.fields:
        if definition.field_type != "image":
            continue
        value = form.fields.get(definition.key)
        if value and value.value and value.source_document_id in assets:
            slots.append((definition.pdf_field_name, value.source_document_id))
    if not slots:
        return
    images = {}
    for document_id in {document_id for _, document_id in slots}:
        content = assets[document_id]
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
        # Embed once, then reuse the same image XObject in each widget appearance.
        # The scratch page is removed; ordinary form fields and page content stay.
        page = document.new_page(width=width, height=height)
        xref = page.insert_image(page.rect, stream=content)
        document.delete_page(document.page_count - 1)
        images[document_id] = (xref, width, height)
    slots = dict(slots)
    for page in document:
        for widget in page.widgets() or []:
            if widget.field_name not in slots:
                continue
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE and document.xref_get_key(widget.xref, "V")[0] != "null":
                continue
            image_xref, image_width, image_height = images[slots[widget.field_name]]
            width, height = widget.rect.width, widget.rect.height
            scale = min((width - 2) / image_width, (height - 2) / image_height)
            drawn_width, drawn_height = image_width * scale, image_height * scale
            x, y = (width - drawn_width) / 2, (height - drawn_height) / 2
            appearance = document.get_new_xref()
            document.update_object(appearance,
                f"<< /Type /XObject /Subtype /Form /BBox [0 0 {width} {height}] "
                f"/Resources << /XObject << /Asset {image_xref} 0 R >> >> >>")
            document.update_stream(appearance,
                (f"q 1 1 1 rg 0 0 {width} {height} re f "
                 f"{drawn_width} 0 0 {drawn_height} {x} {y} cm /Asset Do Q").encode("ascii"))
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                # Unsigned /Sig controls can suppress their /AP in PDF viewers.
                # This is an uploaded ink image, so use a read-only image button
                # in the filled copy rather than a cryptographic signing control.
                parent_type, parent = document.xref_get_key(widget.xref, "Parent")
                field_xref = int(parent.split()[0]) if parent_type == "xref" else widget.xref
                for xref in {field_xref, widget.xref}:
                    document.xref_set_key(xref, "FT", "/Btn")
                    document.xref_set_key(xref, "Ff", "65537")
            document.xref_set_key(widget.xref, "AP", f"<< /N {appearance} 0 R >>")
