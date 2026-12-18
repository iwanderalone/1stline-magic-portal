"""Asset Disposal Form: numbering, what NetBox fills in, and the PDF itself."""
import io

import pytest
from fastapi import HTTPException
from pypdf import PdfReader

from app.api import disposals as api
from app.schemas.schemas import NetboxDeviceDetail
from app.services import disposal_service as ds


def _device(**over):
    raw = {
        "id": 7, "name": "VIO-LT-0042",
        "device_type": {"id": 1, "name": "MacBook Pro 14", "display": "MacBook Pro 14"},
        "role": {"id": 2, "name": "Laptop", "display": "Laptop"},
        "manufacturer": {"id": 3, "name": "Apple", "display": "Apple"},
        "location": {"id": 4, "name": "702 Desk 12", "display": "702 Desk 12"},
        "site": {"id": 5, "name": "Dubai", "display": "Dubai"},
        "status": {"name": "active", "display": "Active"},
        "serial": "C02XYZ", "asset_tag": "01234",
        "procurement": {"supplier": "Jumbo", "invoice_no": "INV-555",
                        "delivery_date": "2024-02-03", "net_price": "7499,00"},
    }
    raw.update(over)
    return NetboxDeviceDetail.model_validate(raw)


def test_ref_no_format():
    assert ds.ref_no("IT", 2026, 1) == "IT_2026_0001"
    assert ds.ref_no("OM", 2025, 123) == "OM_2025_0123"


def test_asset_info_from_netbox():
    a = ds.asset_info(_device())
    assert a["asset_name"] == "VIO-LT-0042 (MacBook Pro 14)"
    assert a["category"] == "Laptop" and a["manufacturer"] == "Apple"
    assert a["location"] == "702 Desk 12"
    assert a["date_acquired"] == "03/02/2024"
    assert a["purchase_cost"] == "7499,00 (excl. VAT)"
    # No location → the site; nothing bought → blanks, not "None".
    b = ds.asset_info(_device(location=None, procurement=None, name=None))
    assert b["location"] == "Dubai"
    assert b["asset_name"] == "MacBook Pro 14"
    assert b["invoice_no"] == b["purchase_cost"] == b["date_acquired"] == ""


def test_pdf_has_the_values_and_one_tick():
    pdf = ds.fill_pdf({"ref_no": "IT_2026_0003", "department": "IT", "asset_tag": "01234",
                       "reason": "lost", "method": "recycling"})
    f = PdfReader(io.BytesIO(pdf)).get_fields()
    assert f["form_ref_no_2"]["/V"] == "IT_2026_0003"
    assert f["asset_tag_no_5"]["/V"] == "01234"
    assert f["reason_lost_18"]["/V"] == "/Yes"
    assert f["reason_obsolete_14"]["/V"] == "/Off"
    assert f["method_recycling_21"]["/V"] == "/Yes"
    assert not f["approval_0_name_36"].get("/V")         # signatures are left to people


def test_cyrillic_is_refused():
    api._latin_only({"custodian_name": "Ivan Petrov", "location": "Desk 12 — window"})
    with pytest.raises(HTTPException) as e:
        api._latin_only({"custodian_name": "Иван Петров"})
    assert e.value.status_code == 422


def test_unknown_asset_field_rejected():
    with pytest.raises(ValueError):
        api.DisposalCreate(device_id=1, asset={"price": "1"})
    assert api.DisposalCreate(device_id=1, reason="eol", asset={"serial": " X1 "}).asset == {"serial": "X1"}


def test_long_values_shrink_to_fit():
    assert ds.fit_size("Laptop", 162) == ds.MAX_FONT
    mid = ds.fit_size("MACBOOK NEO 13-INCH (MHFC4) MB-LGL-01", 162)
    assert ds.MIN_FONT < mid < ds.MAX_FONT
    assert ds._text_width("MACBOOK NEO 13-INCH (MHFC4) MB-LGL-01", mid) <= 158
    assert ds.fit_size("X" * 200, 162) == ds.MIN_FONT
