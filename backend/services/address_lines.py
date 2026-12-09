from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache

import pymupdf

from backend.models import AddressLineLayout, FormFieldDefinition, FormValue


def address_groups(fields: list[FormFieldDefinition]) -> list[list[FormFieldDefinition]]:
    groups: dict[str, dict[int, FormFieldDefinition]] = defaultdict(dict)
    for field in fields:
        if field.read_only or field.field_type not in {"text", "textarea"} or not field.pdf_field_name:
            continue
        name = re.sub(r"([a-z])([A-Z])", r"\1 \2", field.pdf_field_name).lower()
        name = re.sub(r"(?<=[a-z])(?=[1-9]$)|[^a-z0-9]+", " ", name).strip()
        match = re.fullmatch(r"(.*\baddress\b.*?) (?:line )?([1-9])", name)
        if match:
            prefix = match[1].replace("hospital doctor name address", "hospital doctor address")
            groups[prefix][int(match[2])] = field
    return [
        [lines[number] for number in range(1, len(lines) + 1)]
        for lines in groups.values()
        if len(lines) > 1 and all(number in lines for number in range(1, len(lines) + 1))
    ]


def boxed_address_text(value: str) -> str:
    return " ".join(re.sub(r"[.\-\u2010-\u2015]", "", value).split())


def is_address_field(field: FormFieldDefinition) -> bool:
    if field.field_type not in {"text", "textarea"}:
        return False
    semantic = field.semantic_key or ""
    if semantic == "address" or semantic.endswith("_address"):
        return True
    return bool(
        re.search(r"\baddress\s*$", field.label, re.IGNORECASE)
        and not re.search(r"\b(?:e-?mail|ip|web)\s+address\s*$", field.label, re.IGNORECASE)
    )


@lru_cache(maxsize=1)
def _pdf_font():
    return pymupdf.Font("helv")


def address_line_fits(value: str, layout: AddressLineLayout) -> bool:
    text = boxed_address_text(value) if layout.comb else value
    return (
        (layout.max_length is None or len(text) <= layout.max_length)
        and (layout.width is None or _pdf_font().text_length(text, fontsize=4) <= layout.width)
    )


def split_address(value: str, layouts: list[AddressLineLayout]) -> list[str]:
    """Fill successive lines, retaining any excess on the last line for review."""
    remaining = " ".join(value.split())

    def fitting_prefix(text, layout):
        lower, upper = 0, len(text)
        while lower < upper:
            middle = (lower + upper + 1) // 2
            if address_line_fits(text[:middle].rstrip(), layout):
                lower = middle
            else:
                upper = middle - 1
        return lower

    def can_fit(text, following):
        for layout in following:
            text = text[fitting_prefix(text, layout):].lstrip()
        return not text

    parts = []
    for index, layout in enumerate(layouts[:-1]):
        limit = fitting_prefix(remaining, layout)
        cut = limit
        if 0 < limit < len(remaining):
            boundaries = [
                offset for offset in range(1, limit + 1)
                if remaining[offset].isspace() or remaining[offset - 1] in " ,;"
            ]
            if boundaries:
                following = layouts[index + 1:]
                fits_with_hard_split = can_fit(remaining[limit:].lstrip(), following)
                preferred = boundaries[-1]
                if not fits_with_hard_split or can_fit(remaining[preferred:].lstrip(), following):
                    cut = preferred
        parts.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    return [*parts, remaining]


def apply_address_lines(
    fields: dict[str, FormValue], group: list[FormFieldDefinition], *, selected: bool = False,
) -> None:
    layouts = [field.address_line_layout for field in group if field.address_line_layout is not None]
    if len(layouts) != len(group):
        return
    first = fields[group[0].key]
    if selected:
        first.selected_option_value = first.value
    parts = split_address(first.value, layouts)
    first.value = parts[0]
    for definition, part in zip(group[1:], parts[1:], strict=True):
        previous = fields.get(definition.key)
        fields[definition.key] = FormValue(
            value=part,
            options=previous.options if previous else [],
            source=first.source if part else "empty",
            source_document_id=first.source_document_id if part else None,
            source_document_name=first.source_document_name if part else None,
            confidence=first.confidence if part else None,
            user_edited=first.user_edited,
        )
