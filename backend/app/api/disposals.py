"""Inventory → Disposal: Accounting's Asset Disposal Form for NetBox devices.

One form per device. Writing it takes the next number (IT_2026_0001…) and sets
the device's NetBox status to `failed` — Accounting's rule is that fixed
assets are never deleted from NetBox. The form waits for its signed scan like
a handover does; until then it can be cancelled, which puts the old status
back and frees the number if it was the latest.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_or_404, require_admin_or_manager
from app.models.models import DisposalRecord, User, utcnow
from app.schemas.schemas import BaseOrmModel, NetboxDeviceUpdate
from app.services import disposal_service as ds
from app.services import intake_service as intake
from app.services import netbox_service as nbs
from app.services.audit import log_action

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tools/inventory/disposals", tags=["tools"])

DISPOSED_STATUS = "failed"
Dept = Literal["IT", "OM", "BS"]
ASSET_KEYS = ("asset_name", "asset_tag", "serial", "category", "manufacturer", "location",
              "invoice_no", "supplier", "date_acquired", "purchase_cost")


class DisposalCreate(BaseModel):
    device_id: int
    dept: Dept = "IT"
    date_submitted: Optional[date] = None          # the browser's local date; server date if absent
    asset: dict[str, str] = {}                     # section 1 as shown (and possibly corrected) in the form
    reason: Optional[Literal[tuple(ds.REASONS)]] = None      # type: ignore[valid-type]
    reason_other: str = Field("", max_length=200)
    method: Optional[Literal[tuple(ds.METHODS)]] = None      # type: ignore[valid-type]
    method_other: str = Field("", max_length=200)
    custodian_name: str = Field("", max_length=120)
    custodian_department: str = Field("", max_length=120)

    @field_validator("asset")
    @classmethod
    def _known_keys(cls, v: dict[str, str]) -> dict[str, str]:
        unknown = set(v) - set(ASSET_KEYS)
        if unknown:
            raise ValueError(f"Unknown asset field(s): {', '.join(sorted(unknown))}")
        return {k: (s or "").strip()[:200] for k, s in v.items()}


class DisposalOut(BaseOrmModel):
    id: int
    ref_no: str
    dept: str
    netbox_device_id: int
    device: dict
    form: dict
    prev_status: Optional[str] = None
    status: str
    signed_url: Optional[str] = None
    signed_uploaded_by: Optional[str] = None
    signed_at: Optional[datetime] = None
    created_by: Optional[str] = None
    created_at: datetime

    @field_validator("device", "form", mode="before")
    @classmethod
    def _json(cls, v):
        return json.loads(v) if isinstance(v, str) else v


class DisposalPrefill(BaseModel):
    asset: dict[str, str]
    next_ref_no: str
    device_status: Optional[str] = None
    open_ref_no: Optional[str] = None     # a form already written for this device


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="NetBox is not configured")


def _latin_only(form: dict) -> None:
    """The form's font is Helvetica (WinAnsi): Cyrillic would print as gaps."""
    for key, value in form.items():
        if isinstance(value, str):
            try:
                value.encode("cp1252")
            except UnicodeEncodeError:
                raise HTTPException(status_code=422,
                                    detail=f"'{value}' — use Latin letters, the form cannot print this text")


def _device_label(device) -> str:
    type_name = (device.device_type.display or device.device_type.name) if device.device_type else ""
    return device.name or type_name or f"Device #{device.id}"


@router.get("/prefill", response_model=DisposalPrefill)
async def prefill(
    device_id: int,
    dept: Dept = "IT",
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin_or_manager),
):
    if not nbs.enabled():
        raise _unavailable()
    try:
        device = await nbs.get_device(device_id)
    except nbs.NetboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    year = date.today().year
    existing = (await db.execute(
        select(DisposalRecord.ref_no).where(DisposalRecord.netbox_device_id == device_id)
    )).scalars().first()
    return DisposalPrefill(
        asset=ds.asset_info(device),
        next_ref_no=ds.ref_no(dept, year, await ds.next_seq(db, dept, year)),
        device_status=device.status.name if device.status else None,
        open_ref_no=existing,
    )


@router.get("", response_model=list[DisposalOut])
async def list_disposals(
    status: Optional[str] = Query(default=None, pattern="^(pending|signed)$"),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin_or_manager),
):
    stmt = select(DisposalRecord).order_by(desc(DisposalRecord.created_at)).limit(limit)
    if status:
        stmt = stmt.where(DisposalRecord.status == status)
    return (await db.execute(stmt)).scalars().all()


@router.post("", response_model=DisposalOut, status_code=201,
             summary="Write a disposal form",
             description="Takes the next number for the department and year, sets the device's NetBox "
                         "status to failed and stores the form. Download it from /{id}/form.pdf.")
async def create_disposal(
    req: DisposalCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_or_manager),
):
    if not nbs.enabled():
        raise _unavailable()
    if not req.reason and not req.reason_other.strip():
        raise HTTPException(status_code=422, detail="Choose a reason for disposal")
    if not req.method and not req.method_other.strip():
        raise HTTPException(status_code=422, detail="Choose a disposal method")
    taken = (await db.execute(
        select(DisposalRecord.ref_no).where(DisposalRecord.netbox_device_id == req.device_id)
    )).scalars().first()
    if taken:
        raise HTTPException(status_code=409, detail=f"This device already has disposal form {taken}")
    try:
        device = await nbs.get_device(req.device_id)
    except nbs.NetboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))

    submitted = req.date_submitted or date.today()
    form = {
        **ds.asset_info(device), **req.asset,
        "department": ds.DEPARTMENTS[req.dept],
        "date_submitted": ds.fmt_date(submitted),
        "reason": req.reason, "reason_other": req.reason_other.strip(),
        "method": req.method, "method_other": req.method_other.strip(),
        "custodian_name": req.custodian_name.strip(),
        "custodian_department": req.custodian_department.strip(),
        "custodian_date": ds.fmt_date(submitted),
    }
    _latin_only(form)
    prev_status = device.status.name if device.status else None
    snapshot = {"id": device.id, "label": _device_label(device),
                "asset_tag": device.asset_tag, "serial": device.serial}

    # The number: max + 1; a parallel form taking it first makes the insert
    # fail on the unique constraint, and we take the one after.
    record = None
    for _attempt in range(3):
        seq = await ds.next_seq(db, req.dept, submitted.year)
        ref = ds.ref_no(req.dept, submitted.year, seq)
        record = DisposalRecord(
            ref_no=ref, dept=req.dept, year=submitted.year, seq=seq,
            netbox_device_id=device.id, device=json.dumps(snapshot),
            form=json.dumps({**form, "ref_no": ref}), prev_status=prev_status,
            status="pending", created_by=user.username,
        )
        db.add(record)
        try:
            await db.flush()
            break
        except IntegrityError:
            await db.rollback()
            record = None
    if record is None:
        raise HTTPException(status_code=409, detail="Could not take a form number — try again")

    if prev_status != DISPOSED_STATUS:
        try:
            await nbs.update_device(device.id, NetboxDeviceUpdate(status=DISPOSED_STATUS))
        except nbs.NetboxError as exc:
            await db.rollback()
            raise HTTPException(status_code=exc.status_code, detail=f"NetBox status not changed: {exc}")

    await log_action(db, user, "inventory_disposal",
                     f"Disposal form {record.ref_no} for {snapshot['label']} "
                     f"({snapshot['asset_tag'] or 'no tag'}), NetBox status {prev_status} → {DISPOSED_STATUS}")
    await db.commit()
    await db.refresh(record)
    return record


@router.get("/{record_id}/form.pdf", summary="The filled form, named after its number")
async def download_form(
    record_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin_or_manager),
):
    record = await get_or_404(db, DisposalRecord, record_id)
    pdf = ds.fill_pdf(json.loads(record.form))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{record.ref_no}.pdf"'})


@router.post("/{record_id}/signed", response_model=DisposalOut,
             summary="Attach the signed form",
             description="Uploads the signed scan to NetBox and binds it to the device.")
async def upload_signed(
    record_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_or_manager),
):
    if not nbs.enabled():
        raise _unavailable()
    record = await get_or_404(db, DisposalRecord, record_id)
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in intake.INVOICE_TYPES:
        raise HTTPException(status_code=415, detail="PDF, PNG or JPG only")
    content = await file.read(intake.INVOICE_MAX_BYTES + 1)
    if len(content) > intake.INVOICE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 15 MB")
    if not content:
        raise HTTPException(status_code=422, detail="The file is empty")
    try:
        attachment = await nbs.upload_attachment(
            filename=intake.attachment_filename(f"{record.ref_no}-signed", ext),
            content=content, display_name=f"{record.ref_no} — asset disposal (signed)",
            content_type=intake.INVOICE_TYPES[ext],
        )
        await nbs.bind_attachment(attachment["id"], record.netbox_device_id)
    except nbs.NetboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    if record.signed_attachment_id and record.signed_attachment_id != attachment["id"]:
        await nbs.delete_attachment(record.signed_attachment_id)   # a re-upload replaces the old scan
    record.signed_attachment_id = attachment["id"]
    record.signed_url = attachment.get("file")
    record.status = "signed"
    record.signed_at = utcnow()
    record.signed_uploaded_by = user.username
    await log_action(db, user, "inventory_disposal_signed",
                     f"Signed disposal form {record.ref_no} attached (attachment #{attachment['id']})")
    await db.commit()
    await db.refresh(record)
    return record


@router.delete("/{record_id}", status_code=204,
               summary="Cancel a disposal form written by mistake",
               description="Only before the signed copy is attached: puts the device's NetBox status back "
                           "and deletes the form. Cancelling the latest form frees its number.")
async def cancel_disposal(
    record_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_or_manager),
):
    if not nbs.enabled():
        raise _unavailable()
    record = await get_or_404(db, DisposalRecord, record_id)
    if record.status != "pending":
        raise HTTPException(status_code=409, detail="The signed form is already attached — it has gone to Accounting")
    if record.prev_status and record.prev_status != DISPOSED_STATUS:
        try:
            await nbs.update_device(record.netbox_device_id, NetboxDeviceUpdate(status=record.prev_status))
        except nbs.NetboxNotFoundError:
            pass
        except nbs.NetboxError as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"NetBox status not restored: {exc}")
    await log_action(db, user, "inventory_disposal_cancelled",
                     f"Disposal form {record.ref_no} cancelled, NetBox status back to {record.prev_status}")
    await db.delete(record)
    await db.commit()
    return Response(status_code=204)
