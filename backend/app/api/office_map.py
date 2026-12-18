"""Inventory → Map: office floor plans bound to NetBox locations."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, get_or_404, require_admin, require_admin_or_manager
from app.models.models import OfficeMapChange, OfficeMapItem, User
from app.services import netbox_service as nbs
from app.services import office_map_changes as omc
from app.services import office_map_service as oms
from app.services.audit import log_action

router = APIRouter(prefix="/tools/office-map", tags=["office-map"])


class MapItemPatch(BaseModel):
    x: Optional[float] = None
    y: Optional[float] = None
    w: Optional[float] = Field(None, gt=0)
    h: Optional[float] = Field(None, gt=0)
    label: Optional[str] = Field(None, max_length=100)
    note: Optional[str] = Field(None, max_length=300)
    zone: Optional[str] = Field(None, max_length=100)


def _netbox_error(exc: nbs.NetboxError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("")
async def get_map(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    from app.core.config import get_settings
    return {"areas": await oms.get_map(db), "netbox": nbs.enabled(),
            "netbox_url": get_settings().NETBOX_URL.rstrip("/") or None}


@router.get("/occupancy")
async def get_occupancy(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    if not nbs.enabled():
        return {}
    ids = [i["location_id"] for a in await oms.get_map(db) for i in a["items"] if i["location_id"]]
    try:
        data = await oms.occupancy(ids)
    except nbs.NetboxError as exc:
        raise _netbox_error(exc) from exc
    return {str(k): v for k, v in data.items()}


@router.get("/racks/{rack_id}/elevation.svg")
async def rack_elevation(rack_id: int, face: Literal["front", "rear"] = "front",
                         _: User = Depends(get_current_user)):
    try:
        svg = await oms.rack_elevation_svg(rack_id, face)
    except nbs.NetboxError as exc:
        raise _netbox_error(exc) from exc
    # Served as an image, never inlined: the SVG links back into NetBox and
    # must not run in the portal's origin.
    return Response(content=svg, media_type="image/svg+xml",
                    headers={"Cache-Control": "private, max-age=60",
                             "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


@router.patch("/items/{item_id}")
async def patch_item(item_id: int, body: MapItemPatch, db: AsyncSession = Depends(get_db),
                     user: User = Depends(require_admin_or_manager)):
    item = await get_or_404(db, OfficeMapItem, item_id)
    return await oms.update_item(db, item, body.model_dump(exclude_unset=True))


class ChangeProposal(BaseModel):
    kind: Literal["layout", "device_move", "bind", "create_location", "rename_zone", "rename_location"]
    placements: Optional[list[dict]] = None     # layout: [{item_id, zone, row, col}]
    moved: Optional[int] = None                 # layout: the item that was dragged
    device_id: Optional[int] = None             # device_move
    location_id: Optional[int] = None           # device_move target / bind target (null = unlink)
    item_id: Optional[int] = None               # bind / create_location
    name: Optional[str] = Field(None, max_length=100)   # create_location / rename_location
    area_id: Optional[int] = None               # rename_zone
    zone: Optional[str] = Field(None, max_length=100)
    title: Optional[str] = Field(None, max_length=100)


class ChangeDecision(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=500)
    approve: bool


@router.get("/changes", summary="Pending changes, or the change log")
async def list_changes(
    status: Literal["pending", "log"] = "pending",
    limit: int = 200,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(OfficeMapChange)
    stmt = (stmt.where(OfficeMapChange.status == "pending").order_by(OfficeMapChange.id) if status == "pending"
            else stmt.where(OfficeMapChange.status != "pending").order_by(desc(OfficeMapChange.decided_at)).limit(min(limit, 500)))
    return [omc.change_out(c) for c in (await db.execute(stmt)).scalars()]


@router.post("/changes", summary="Propose a change — nothing is written until it is approved")
async def propose_change(body: ChangeProposal, db: AsyncSession = Depends(get_db),
                         user: User = Depends(require_admin_or_manager)):
    try:
        change = await omc.propose(db, user, body.model_dump(exclude_unset=True))
    except nbs.NetboxError as exc:
        raise _netbox_error(exc) from exc
    await db.commit()
    return omc.change_out(change) if change else None


@router.post("/changes/decide", summary="Approve (apply) or reject pending changes")
async def decide_changes(body: ChangeDecision, db: AsyncSession = Depends(get_db),
                         user: User = Depends(require_admin_or_manager)):
    changes = await omc.decide(db, user, body.ids, body.approve)
    if changes:
        applied = sum(c.status == "applied" for c in changes)
        failed = sum(c.status == "failed" for c in changes)
        await log_action(db, user, "office_map_changes",
                         (f"Approved {len(changes)} map change(s): {applied} applied, {failed} failed"
                          if body.approve else f"Rejected {len(changes)} map change(s)")
                         + f" (#{', #'.join(str(c.id) for c in changes)})")
    await db.commit()
    return [omc.change_out(c) for c in changes]


@router.post("/changes/{change_id}/revert", summary="Propose undoing an applied change")
async def revert_change(change_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(require_admin_or_manager)):
    change = await get_or_404(db, OfficeMapChange, change_id)
    rev = await omc.propose_revert(db, user, change)
    await db.commit()
    return omc.change_out(rev)


@router.post("/import")
async def import_map(data: dict, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    """Replace plans from a JSON export (see office_map_service.import_map)."""
    if not isinstance(data.get("areas"), list) or not data["areas"]:
        raise HTTPException(status_code=422, detail="expected {areas: [...]}")
    try:
        report = await oms.import_map(db, data)
    except nbs.NetboxError as exc:
        raise _netbox_error(exc) from exc
    await log_action(db, admin, "office_map_import", json_summary(report))
    await db.commit()
    return report


def json_summary(report: dict) -> str:
    parts = [f"{a['slug']}: {a['bound']}/{a['items']} bound" for a in report["areas"]]
    return "; ".join(parts) + (f"; unbound: {', '.join(map(str, report['unbound']))}" if report["unbound"] else "")
