"""A handover may be saved before anyone knows who it is for, and completed later."""
import json
from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document
from fastapi import HTTPException

from app.api import tools
from app.models.models import HandoverRecord
from app.schemas.schemas import HandoverRecord as RecordIn, HandoverRecordOut, NetboxDeviceDetail
from app.services import netbox_service as nbs

USER = SimpleNamespace(id=1, username="op")


class _DB:
    """Just the calls record_handover makes, over one in-memory table."""
    def __init__(self):
        self.rows = []

    async def execute(self, _stmt):
        rows = [r for r in self.rows if r.status == "pending"]
        return SimpleNamespace(scalars=lambda: iter(rows))

    def add(self, obj):
        if isinstance(obj, HandoverRecord):
            obj.id = len(self.rows) + 1
            self.rows.append(obj)

    async def commit(self):
        pass


@pytest.fixture
def netbox(monkeypatch):
    calls = SimpleNamespace(docs=[], assigned=[], deleted=[])

    async def get_contact(cid):
        return {"id": cid, "name": f"Person {cid}"}

    async def get_device(did):
        return NetboxDeviceDetail.model_construct(id=did, name="P3", serial="S1", asset_tag="2586", device_type=None)

    async def active_assignment_for(_):
        return None

    async def upload_attachment(*, content, **kw):
        calls.docs.append(content)
        return {"id": 100 + len(calls.docs), "file": "http://nb.test/f.docx"}

    async def bind_attachment(*a, **kw):
        return {}

    async def create_handover_assignment(**kw):
        calls.assigned.append(kw)
        return {"id": 900 + len(calls.assigned)}

    async def delete_attachment(aid):
        calls.deleted.append(aid)

    async def get_or_404(db, _model, rid):
        return next(r for r in db.rows if r.id == rid)

    async def log_action(*a, **kw):
        pass

    for fn in (get_contact, get_device, active_assignment_for, upload_attachment,
               bind_attachment, create_handover_assignment, delete_attachment):
        monkeypatch.setattr(nbs, fn.__name__, fn)
    monkeypatch.setattr(nbs, "enabled", lambda: True)
    monkeypatch.setattr(tools, "get_or_404", get_or_404)
    monkeypatch.setattr(tools, "log_action", log_action)
    return calls


def _payload(**kw):
    return RecordIn(**{"device_ids": [5], "date": date(2026, 12, 16), **kw})


async def test_saved_without_people_then_completed_in_place(netbox):
    db = _DB()
    res = await tools.record_handover(_payload(purpose="Shoot"), db, USER)
    assert res.assignments == [] and netbox.assigned == []
    Document(BytesIO(netbox.docs[0]))      # a valid document with blanks

    row = db.rows[0]
    out = HandoverRecordOut.model_validate({
        "id": row.id, "employee_contact_id": row.employee_contact_id, "employee_name": row.employee_name,
        "handover_date": row.handover_date, "devices": row.devices, "assignment_ids": row.assignment_ids,
        "form": row.form, "status": row.status, "created_at": "2026-12-16T10:00:00Z"})
    assert out.employee_contact_id is None and out.assignment_ids == [] and out.form.purpose == "Shoot"

    with pytest.raises(HTTPException) as e:          # no holder in NetBox to sign for
        await tools.upload_signed_handover(row.id, None, db, USER)
    assert e.value.status_code == 409

    await tools.record_handover(
        _payload(record_id=row.id, employee_contact_id=7, signed_by_contact_id=8, position="Editor"), db, USER)
    assert len(db.rows) == 1 and json.loads(row.assignment_ids) == [901]
    assert row.employee_name == "Person 7"
    assert netbox.assigned[0]["contact_id"] == 7 and netbox.assigned[0]["signed_by_id"] == 8
    assert netbox.deleted == [101]                   # the blank draft is replaced

    with pytest.raises(HTTPException) as e:          # cannot be completed twice
        await tools.record_handover(_payload(record_id=row.id), db, USER)
    assert e.value.status_code == 409


async def test_signer_missing_is_incomplete_too(netbox):
    db = _DB()
    await tools.record_handover(_payload(employee_contact_id=7), db, USER)
    assert netbox.assigned == [] and db.rows[0].employee_name == "Person 7"


async def test_device_on_an_incomplete_handover_is_not_handed_out_again(netbox):
    db = _DB()
    await tools.record_handover(_payload(), db, USER)
    with pytest.raises(HTTPException) as e:
        await tools.record_handover(_payload(employee_contact_id=7, signed_by_contact_id=8), db, USER)
    assert e.value.status_code == 409 and "unfinished handover" in e.value.detail
