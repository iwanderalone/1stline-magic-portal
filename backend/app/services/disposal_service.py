"""Asset Disposal Form (Accounting's fillable PDF, templates/asset_disposal_form.pdf).

Accounting's rules (Dec 2026):
  - fixed assets are never deleted from NetBox — their status goes active → failed;
  - each form has a number Department_Year_NNNN (OM / BS / IT), sequential per
    department and restarting every year; the file is named after it;
  - the signed form goes to Accounting by mail.

The portal fills sections 1–3 from NetBox; 4 (Finance) and 5 (signatures)
stay blank for people to complete on paper.
"""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from typing import Optional

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import DisposalRecord

TEMPLATE_PATH = Path(__file__).parent / "templates" / "asset_disposal_form.pdf"

# Code in the number → what goes into the form's Department field.
DEPARTMENTS = {
    "IT": "IT",
    "OM": "Office Management",
    "BS": "MCR / Broadcast",
}

REASONS = {
    "obsolete": "reason_obsolete_14",
    "damaged": "reason_damaged_15",
    "eol": "reason_eol_16",
    "replacement": "reason_replacement_17",
    "lost": "reason_lost_18",
}
METHODS = {
    "sale": "method_sale_20",
    "recycling": "method_recycling_21",
    "scrap": "method_scrap_22",
    "return": "method_return_23",
    "destruction": "method_destruction_24",
}

# Form value key → PDF text field.
TEXT_FIELDS = {
    "department": "department_1",
    "ref_no": "form_ref_no_2",
    "date_submitted": "date_submitted_3",
    "asset_name": "asset_name_type_4",
    "asset_tag": "asset_tag_no_5",
    "serial": "serial_no_6",
    "category": "asset_category_7",
    "manufacturer": "manufacturer_8",
    "location": "location_9",
    "invoice_no": "invoice_no_10",
    "supplier": "supplier_11",
    "date_acquired": "date_acquired_12",
    "purchase_cost": "original_purchase_cost_13",
    "reason_other": "other_19",
    "method_other": "other_25",
    "custodian_name": "custodian_name_26",
    "custodian_department": "custodian_department_27",
    "custodian_date": "custodian_date_29",
}


def ref_no(dept: str, year: int, seq: int) -> str:
    return f"{dept}_{year}_{seq:04d}"


async def next_seq(db: AsyncSession, dept: str, year: int) -> int:
    """The next free number. A cancelled form is deleted, so cancelling the
    latest one hands its number to the next form (it was never sent)."""
    current = (await db.execute(
        select(func.max(DisposalRecord.seq)).where(DisposalRecord.dept == dept, DisposalRecord.year == year)
    )).scalar()
    return (current or 0) + 1


def fmt_date(d: Optional[date | str]) -> str:
    """dd/mm/yyyy, as Accounting writes dates."""
    if not d:
        return ""
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    return d.strftime("%d/%m/%Y")


def asset_info(device) -> dict:
    """Section 1 from a NetboxDeviceDetail."""
    p = device.procurement
    type_name = (device.device_type.display or device.device_type.name) if device.device_type else ""
    name = device.name or ""
    asset_name = f"{name} ({type_name})" if name and type_name and name != type_name else (type_name or name)
    loc = device.location or device.site
    cost = (p.net_price if p else None) or ""
    return {
        "asset_name": asset_name,
        "asset_tag": device.asset_tag or "",
        "serial": device.serial or "",
        "category": (device.role.display or device.role.name) if device.role else "",
        "manufacturer": (device.manufacturer.display or device.manufacturer.name) if device.manufacturer else "",
        "location": (loc.display or loc.name) if loc else "",
        "invoice_no": (p.invoice_no if p else None) or "",
        "supplier": (p.supplier if p else None) or "",
        "date_acquired": fmt_date(p.delivery_date if p else None),
        "purchase_cost": f"{cost} (excl. VAT)" if cost else "",
    }


# Helvetica advance widths (per 1000 em) — enough to shrink a long value
# into its field instead of letting the viewer clip it.
_NARROW = set("ijlI.,:;'|!()[]{} -/")
_WIDE = set("MWmw@%")
MIN_FONT, MAX_FONT = 5.5, 9.0


def _text_width(text: str, size: float) -> float:
    total = 0
    for c in text:
        total += 278 if c in _NARROW else 889 if c in _WIDE else 667 if c.isupper() else 556
    return total * size / 1000


def fit_size(text: str, field_width: float) -> float:
    """The largest size ≤ 9 pt at which `text` fits; MIN_FONT if nothing does."""
    room = field_width - 4                       # the field's own padding
    size = MAX_FONT
    while size > MIN_FONT and _text_width(text, size) > room:
        size -= 0.5
    return size


def fill_pdf(form: dict) -> bytes:
    """The template with `form` written into its fields. pypdf draws the text
    appearances itself; NeedAppearances stays off, because viewers that
    honour it redraw the checkboxes without their borders. The form stays
    fillable for the Finance and signature sections."""
    reader = PdfReader(str(TEMPLATE_PATH))
    writer = PdfWriter()
    writer.append(reader)
    values = {pdf: str(form.get(key) or "") for key, pdf in TEXT_FIELDS.items()}
    for key, pdf in REASONS.items():
        values[pdf] = "/Yes" if form.get("reason") == key else "/Off"
    for key, pdf in METHODS.items():
        values[pdf] = "/Yes" if form.get("method") == key else "/Off"
    for page in writer.pages:
        # The underlines are page drawing; a border colour on the widget would
        # make pypdf box every filled field.
        for annot in page.get("/Annots") or []:
            w = annot.get_object()
            mk = w.get("/MK")
            if w.get("/FT") == "/Tx" and mk is not None and "/BC" in mk:
                del mk["/BC"]
            value = values.get(w.get("/T"))
            if w.get("/FT") == "/Tx" and value:
                x0, _, x1, _ = (float(v) for v in w["/Rect"])
                size = fit_size(value, x1 - x0)
                w[NameObject("/DA")] = TextStringObject(f"/Helv {size:g} Tf 0 0 0 rg")
        writer.update_page_form_field_values(page, values, auto_regenerate=False)
    writer.set_need_appearances_writer(False)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
