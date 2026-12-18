"""Changes made on the office map, proposed → approved → applied (the change log).

Nothing a person drags on the map reaches NetBox straight away: every move
becomes a pending OfficeMapChange, and only an admin/manager approving it
applies it. Each change stores both sides, so an applied one can be undone —
by proposing the opposite change, which needs approval like any other.

Before a NetBox write the device (or item) is checked to be still where the
proposal found it; if someone moved it meanwhile, the change fails instead of
overwriting their move.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import OfficeMapArea, OfficeMapChange, OfficeMapItem, User, utcnow
from app.services import netbox_service as nbs
from app.services import office_map_service as oms

logger = logging.getLogger(__name__)

KINDS = ("layout", "device_move", "bind", "create_location", "rename_zone", "rename_location")


def change_out(c: OfficeMapChange) -> dict:
    return {
        "id": c.id, "kind": c.kind, "area_id": c.area_id, "payload": json.loads(c.payload),
        "status": c.status, "error": c.error, "revert_of": c.revert_of,
        "proposed_by": c.proposed_by, "proposed_at": c.proposed_at,
        "decided_by": c.decided_by, "decided_at": c.decided_at,
    }


async def _location(location_id: int) -> dict:
    try:
        return (await nbs._request("GET", f"{nbs.LOCATIONS_PATH}{location_id}/")).json()
    except nbs.NetboxNotFoundError:
        raise HTTPException(status_code=404, detail=f"NetBox location #{location_id} not found")


async def _device_raw(device_id: int) -> dict:
    try:
        return (await nbs._request("GET", f"{nbs.DEVICES_PATH}{device_id}/")).json()
    except nbs.NetboxNotFoundError:
        raise HTTPException(status_code=404, detail=f"NetBox device #{device_id} not found")


def _device_label(raw: dict) -> str:
    dt = raw.get("device_type") or {}
    model = " ".join(filter(None, [((dt.get("manufacturer") or {}).get("name")), dt.get("model")]))
    name = raw.get("name") or model or f"#{raw['id']}"
    tag = raw.get("asset_tag")
    role = (raw.get("role") or {}).get("name")
    return " · ".join(filter(None, [role, name, tag]))


def _place(i: OfficeMapItem) -> dict:
    return {"zone": i.zone, "row": i.grid_row, "col": i.grid_col}


async def _pending(db: AsyncSession, kind: str) -> list[OfficeMapChange]:
    return list((await db.execute(
        select(OfficeMapChange).where(OfficeMapChange.kind == kind, OfficeMapChange.status == "pending")
    )).scalars())


# ─── propose ─────────────────────────────────────────────────────────

async def propose(db: AsyncSession, user: User, body: dict) -> Optional[OfficeMapChange]:
    """Store a pending change. Returns None when the proposal cancels an
    earlier pending one out (a device moved back to where it is)."""
    kind = body.get("kind")
    if kind == "layout":
        return await _propose_layout(db, user, body)
    if kind == "device_move":
        return await _propose_device_move(db, user, body)
    if kind in ("bind", "create_location"):
        return await _propose_bind(db, user, body, kind)
    if kind == "rename_zone":
        return await _propose_rename_zone(db, user, body)
    if kind == "rename_location":
        return await _propose_rename_location(db, user, body)
    raise HTTPException(status_code=422, detail=f"Unknown change kind: {kind}")


async def _propose_layout(db: AsyncSession, user: User, body: dict) -> OfficeMapChange:
    placements = body.get("placements") or []
    if not placements or len(placements) > 200:
        raise HTTPException(status_code=422, detail="Nothing to move")
    ids = [int(p["item_id"]) for p in placements]
    items = {i.id: i for i in (await db.execute(select(OfficeMapItem).where(OfficeMapItem.id.in_(ids)))).scalars()}
    if len(items) != len(set(ids)):
        raise HTTPException(status_code=404, detail="Map item not found")
    area_ids = {i.area_id for i in items.values()}
    if len(area_ids) != 1:
        raise HTTPException(status_code=422, detail="A layout change stays on one plan")
    moves = []
    for p in placements:
        it = items[int(p["item_id"])]
        row, col = p.get("row"), p.get("col")
        if not (isinstance(row, int) and isinstance(col, int) and 0 <= row < 50 and 0 <= col < 50):
            raise HTTPException(status_code=422, detail="Bad grid position")
        zone = (p.get("zone") or it.zone or "")[:100] or None
        moves.append({"item_id": it.id, "label": it.label, "kind": it.kind,
                      "before": _place(it), "after": {"zone": zone, "row": row, "col": col}})
    moved = body.get("moved")
    change = OfficeMapChange(kind="layout", area_id=area_ids.pop(), proposed_by=user.username,
                             payload=json.dumps({"moved": moved, "moves": moves}))
    db.add(change)
    return change


async def _propose_device_move(db: AsyncSession, user: User, body: dict) -> Optional[OfficeMapChange]:
    device_id, target = int(body.get("device_id") or 0), int(body.get("location_id") or 0)
    if not device_id or not target:
        raise HTTPException(status_code=422, detail="device_id and location_id are required")
    raw = await _device_raw(device_id)
    loc = await _location(target)
    cur = raw.get("location") or {}
    before = {"location_id": cur.get("id"), "location": cur.get("name")}
    after = {"location_id": loc["id"], "location": loc["name"]}
    # One pending move per device: a second drag replaces the first.
    for old in await _pending(db, "device_move"):
        if json.loads(old.payload)["device_id"] == device_id:
            await db.delete(old)
    if before["location_id"] == after["location_id"]:
        return None
    change = OfficeMapChange(kind="device_move", proposed_by=user.username, payload=json.dumps({
        "device_id": device_id, "device": _device_label(raw), "before": before, "after": after,
    }))
    db.add(change)
    return change


async def _propose_bind(db: AsyncSession, user: User, body: dict, kind: str) -> OfficeMapChange:
    item = await db.get(OfficeMapItem, int(body.get("item_id") or 0))
    if item is None:
        raise HTTPException(status_code=404, detail="Map item not found")
    before = {"location_id": item.netbox_location_id, "label": item.label}
    for old in await _pending(db, "bind") + await _pending(db, "create_location"):
        if json.loads(old.payload)["item_id"] == item.id:
            await db.delete(old)
    if kind == "bind":
        target = body.get("location_id")
        if target:
            loc = await _location(int(target))
            taken = (await db.execute(select(OfficeMapItem).where(
                OfficeMapItem.netbox_location_id == loc["id"], OfficeMapItem.id != item.id))).scalars().first()
            if taken:
                raise HTTPException(status_code=409, detail=f"{loc['name']} is already on the map ({taken.label})")
            after = {"location_id": loc["id"], "label": loc["name"]}
        else:
            after = {"location_id": None, "label": item.label}       # undo of a bind
        payload = {"item_id": item.id, "kind": item.kind, "before": before, "after": after}
    else:
        name = (body.get("name") or "").strip()
        if not name or len(name) > 100:
            raise HTTPException(status_code=422, detail="Name the new location")
        existing = (await nbs._request("GET", nbs.LOCATIONS_PATH, params={"name": name})).json()["results"]
        if existing:
            raise HTTPException(status_code=409, detail=f"NetBox already has a location named {name} — link it instead")
        parent = await _sibling_parent(db, item)
        payload = {"item_id": item.id, "kind": item.kind, "name": name, "before": before,
                   "parent_id": parent["parent_id"], "parent": parent["parent"], "site_id": parent["site_id"]}
    change = OfficeMapChange(kind=kind, area_id=item.area_id, proposed_by=user.username, payload=json.dumps(payload))
    db.add(change)
    return change


async def _propose_rename_zone(db: AsyncSession, user: User, body: dict) -> Optional[OfficeMapChange]:
    area = await db.get(OfficeMapArea, int(body.get("area_id") or 0))
    zone, title = (body.get("zone") or "").strip(), (body.get("title") or "").strip()[:100]
    if area is None or not zone or not title:
        raise HTTPException(status_code=422, detail="area_id, zone and title are required")
    has = (await db.execute(select(OfficeMapItem.id).where(
        OfficeMapItem.area_id == area.id, OfficeMapItem.zone == zone).limit(1))).first()
    if not has:
        raise HTTPException(status_code=404, detail=f"No group {zone} on this plan")
    before = json.loads(area.zone_titles or "{}").get(zone) or zone
    for old in await _pending(db, "rename_zone"):
        p = json.loads(old.payload)
        if old.area_id == area.id and p["zone"] == zone:
            await db.delete(old)
    if title == before:
        return None
    change = OfficeMapChange(kind="rename_zone", area_id=area.id, proposed_by=user.username,
                             payload=json.dumps({"zone": zone, "before": before, "after": title}))
    db.add(change)
    return change


async def _propose_rename_location(db: AsyncSession, user: User, body: dict) -> Optional[OfficeMapChange]:
    item = await db.get(OfficeMapItem, int(body.get("item_id") or 0))
    name = (body.get("name") or "").strip()
    if item is None or not item.netbox_location_id:
        raise HTTPException(status_code=422, detail="Only an item linked to NetBox can be renamed there")
    if not name or len(name) > 100:
        raise HTTPException(status_code=422, detail="Give the new name")
    loc = await _location(item.netbox_location_id)
    for old in await _pending(db, "rename_location"):
        if json.loads(old.payload)["item_id"] == item.id:
            await db.delete(old)
    if name == loc["name"]:
        return None
    clash = (await nbs._request("GET", nbs.LOCATIONS_PATH, params={"name": name})).json()["results"]
    if any(c["id"] != loc["id"] for c in clash):
        raise HTTPException(status_code=409, detail=f"NetBox already has a location named {name}")
    change = OfficeMapChange(kind="rename_location", area_id=item.area_id, proposed_by=user.username,
                             payload=json.dumps({"item_id": item.id, "kind": item.kind, "location_id": loc["id"],
                                                 "before": loc["name"], "after": name}))
    db.add(change)
    return change


async def _sibling_parent(db: AsyncSession, item: OfficeMapItem) -> dict:
    """A new location goes where the plan's other locations are (same parent and site)."""
    sibling = (await db.execute(select(OfficeMapItem).where(
        OfficeMapItem.area_id == item.area_id, OfficeMapItem.netbox_location_id.isnot(None)).limit(1))).scalars().first()
    if sibling is None:
        raise HTTPException(status_code=422, detail="No linked location on this plan to copy the site from")
    loc = await _location(sibling.netbox_location_id)
    return {"parent_id": (loc.get("parent") or {}).get("id"), "parent": (loc.get("parent") or {}).get("name"),
            "site_id": (loc.get("site") or {}).get("id")}


# ─── revert ──────────────────────────────────────────────────────────

async def propose_revert(db: AsyncSession, user: User, change: OfficeMapChange) -> OfficeMapChange:
    if change.status != "applied":
        raise HTTPException(status_code=409, detail="Only an applied change can be undone")
    p = json.loads(change.payload)
    if change.kind == "layout":
        moves = [{**m, "before": m["after"], "after": m["before"]} for m in p["moves"]]
        payload, kind = {"moved": p.get("moved"), "moves": moves}, "layout"
    elif change.kind in ("rename_zone", "rename_location"):
        payload, kind = {**p, "before": p["after"], "after": p["before"]}, change.kind
    elif change.kind == "device_move":
        payload, kind = {**p, "before": p["after"], "after": p["before"]}, "device_move"
        if not p["before"]["location_id"]:
            raise HTTPException(status_code=409, detail="The device had no location before — move it somewhere instead")
    else:
        # bind / create_location → tie the item back to what it had. A location
        # created in NetBox stays there; it is only unlinked from the map.
        after = {"location_id": p["before"]["location_id"], "label": p["before"]["label"]}
        before = {"location_id": (p.get("after") or {}).get("location_id") or p.get("created_id"),
                  "label": (p.get("after") or {}).get("label") or p.get("name")}
        payload, kind = {"item_id": p["item_id"], "kind": p.get("kind"), "before": before, "after": after}, "bind"
    rev = OfficeMapChange(kind=kind, area_id=change.area_id, proposed_by=user.username,
                          payload=json.dumps(payload), revert_of=change.id)
    db.add(rev)
    return rev


# ─── apply ───────────────────────────────────────────────────────────

async def decide(db: AsyncSession, user: User, ids: list[int], approve: bool) -> list[OfficeMapChange]:
    changes = list((await db.execute(
        select(OfficeMapChange).where(OfficeMapChange.id.in_(ids), OfficeMapChange.status == "pending")
        .order_by(OfficeMapChange.id)
    )).scalars())
    for c in changes:
        c.decided_by, c.decided_at = user.username, utcnow()
        if not approve:
            c.status = "rejected"
            continue
        try:
            await _apply(db, c)
            c.status, c.error = "applied", None
        except (nbs.NetboxError, HTTPException, ValueError) as exc:
            c.status = "failed"
            c.error = str(getattr(exc, "detail", None) or exc)[:500]
            logger.warning("[office-map] change %s failed: %s", c.id, c.error)
        await db.flush()
    oms.forget_occupancy()
    return changes


async def _apply(db: AsyncSession, c: OfficeMapChange) -> None:
    p: dict[str, Any] = json.loads(c.payload)
    if c.kind == "layout":
        for m in p["moves"]:
            it = await db.get(OfficeMapItem, m["item_id"])
            if it is None:
                continue
            it.zone, it.grid_row, it.grid_col = m["after"]["zone"], m["after"]["row"], m["after"]["col"]
        return

    if c.kind == "rename_zone":
        area = await db.get(OfficeMapArea, c.area_id)
        if area is None:
            raise ValueError("The plan is gone")
        titles = json.loads(area.zone_titles or "{}")
        if p["after"] == p["zone"]:
            titles.pop(p["zone"], None)
        else:
            titles[p["zone"]] = p["after"]
        area.zone_titles = json.dumps(titles, ensure_ascii=False)
        return

    if c.kind == "rename_location":
        loc = await _location(p["location_id"])
        if loc["name"] != p["before"]:
            raise ValueError(f"The location was renamed meanwhile — it is now {loc['name']}; propose again")
        await nbs._request("PATCH", f"{nbs.LOCATIONS_PATH}{p['location_id']}/", json={"name": p["after"]})
        item = await db.get(OfficeMapItem, p["item_id"])
        if item is not None and item.netbox_location_id == p["location_id"]:
            item.label = p["after"]
        return

    if c.kind == "device_move":
        raw = await _device_raw(p["device_id"])
        now = (raw.get("location") or {}).get("id")
        if now != p["before"]["location_id"]:
            raise ValueError(f"The device was moved meanwhile — it is now at "
                             f"{(raw.get('location') or {}).get('name') or 'no location'}; propose the move again")
        await nbs._request("PATCH", f"{nbs.DEVICES_PATH}{p['device_id']}/", json={"location": p["after"]["location_id"]})
        return

    item = await db.get(OfficeMapItem, p["item_id"])
    if item is None:
        raise ValueError("The map item is gone")
    if item.netbox_location_id != p["before"]["location_id"]:
        raise ValueError("The item was re-linked meanwhile — propose again")
    if c.kind == "create_location":
        name = p["name"]
        body = {"name": name, "slug": nbs.slugify(name), "site": p["site_id"], "status": "active"}
        if p.get("parent_id"):
            body["parent"] = p["parent_id"]
        created = (await nbs._request("POST", nbs.LOCATIONS_PATH, json=body)).json()
        p["created_id"] = created["id"]
        c.payload = json.dumps(p)
        await _bind(db, item, created["id"], created["name"])
        return
    await _bind(db, item, p["after"]["location_id"], p["after"]["label"])


async def _bind(db: AsyncSession, item: OfficeMapItem, location_id: Optional[int], label: Optional[str]) -> None:
    if location_id:
        taken = (await db.execute(select(OfficeMapItem).where(
            OfficeMapItem.netbox_location_id == location_id, OfficeMapItem.id != item.id))).scalars().first()
        if taken:
            raise ValueError(f"That location is already on the map ({taken.label})")
    item.netbox_location_id = location_id
    item.label = label
    item.netbox_rack_id = None
    if location_id and item.kind == "rack":
        racks = (await nbs._request("GET", oms.RACKS_PATH, params={"location_id": location_id})).json()["results"]
        item.netbox_rack_id = racks[0]["id"] if racks else None

