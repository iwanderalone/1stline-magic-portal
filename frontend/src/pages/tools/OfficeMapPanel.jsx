import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, apiBlob } from '../../api';
import { Button, EmptyState, Overlay, Tabs, Toast } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';
import DeviceDetailModal from '../../components/DeviceDetailModal';
import OfficeFloor, { DeviceGlyph, deskNo, dropPlacements, itemTitle } from './OfficeFloor';
import { KIT_SLOTS, kitStatus } from './deviceKit';

// Inventory → Map. Geometry comes from the portal (/tools/office-map), what is
// at each desk comes live from NetBox (/occupancy): a desk is a NetBox
// location, its devices are the devices in that location, "sits here" is
// their holders. Drawn by OfficeFloor: the office as it stands, squeezed.

export default function OfficeMapPanel({ user, subPath, navigate }) {
  const { t: tr } = useLang();
  const canEdit = user?.role === 'admin' || user?.role === 'manager';
  const [editing, setEditing] = useState(false);
  const [drag, setDrag] = useState(null);         // {type: 'item'|'device', id}
  const [changes, setChanges] = useState([]);     // pending proposals
  const [dialog, setDialog] = useState(null);     // 'review' | 'log'
  const [locations, setLocations] = useState(null);
  const [map, setMap] = useState(null);           // {areas, netbox, netbox_url}
  const [occ, setOcc] = useState({});             // location_id → {devices, people}
  const [occError, setOccError] = useState(null);
  const [areaSlug, setAreaSlug] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [q, setQ] = useState('');
  const [viewing, setViewing] = useState(null);   // device id in DeviceDetailModal
  const [toast, setToast] = useState(null);

  useEffect(() => {
    api('/tools/office-map').then(d => {
      setMap(d);
      const wanted = (subPath || '').split('/')[0];
      setAreaSlug(d.areas.find(a => a.slug === wanted)?.slug || d.areas[0]?.slug || null);
    }).catch(err => setToast({ message: err.message, type: 'error' }));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const loadOcc = useCallback(() => {
    api('/tools/office-map/occupancy')
      .then(d => { setOcc(d || {}); setOccError(null); })
      .catch(err => setOccError(err.message));
  }, []);
  useEffect(() => { if (map?.netbox) loadOcc(); }, [map?.netbox, loadOcc]);

  const loadChanges = useCallback(() => {
    api('/tools/office-map/changes').then(setChanges).catch(() => {});
  }, []);
  useEffect(() => { loadChanges(); }, [loadChanges]);
  const reloadAll = () => {
    loadChanges(); loadOcc();
    api('/tools/office-map').then(setMap).catch(err => setToast({ message: err.message, type: 'error' }));
  };
  const needLocations = useCallback(() => {
    if (!locations) api('/tools/inventory/locations').then(setLocations).catch(() => setLocations([]));
  }, [locations]);

  // Every edit is a proposal; nothing changes until someone approves it.
  const propose = async (body) => {
    try {
      await api('/tools/office-map/changes', { method: 'POST', body: JSON.stringify(body) });
      setToast({ message: tr('mapProposed'), type: 'success' });
      loadChanges();
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    }
  };

  const baseArea = map?.areas.find(a => a.slug === areaSlug);
  // In edit mode the plan shows the proposed layout, pending moves included.
  const area = useMemo(() => {
    if (!baseArea || !editing) return baseArea;
    const over = new Map();
    const titles = { ...(baseArea.zone_titles || {}) };
    for (const c of changes) {
      if (c.area_id !== baseArea.id) continue;
      if (c.kind === 'layout') for (const m of c.payload.moves) over.set(m.item_id, m.after);
      if (c.kind === 'rename_zone') titles[c.payload.zone] = c.payload.after;
    }
    return {
      ...baseArea,
      zone_titles: titles,
      items: baseArea.items.map(i => (over.has(i.id)
        ? { ...i, zone: over.get(i.id).zone, grid_row: over.get(i.id).row, grid_col: over.get(i.id).col } : i)),
    };
  }, [baseArea, editing, changes]);
  const selected = area?.items.find(i => i.id === selectedId) || null;

  // Items a pending change touches (drawn dashed in edit mode).
  const pendingItems = useMemo(() => {
    const out = new Set();
    if (!area) return out;
    const byLoc = new Map(area.items.filter(i => i.location_id).map(i => [i.location_id, i.id]));
    for (const c of changes) {
      const p = c.payload;
      if (c.kind === 'layout' && p.moved) out.add(p.moved);
      if (['bind', 'create_location', 'rename_location'].includes(c.kind)) out.add(p.item_id);
      if (c.kind === 'device_move') {
        for (const l of [p.before.location_id, p.after.location_id]) if (byLoc.has(l)) out.add(byLoc.get(l));
      }
    }
    return out;
  }, [area, changes]);

  const ed = editing ? {
    drag, setDrag, pending: pendingItems,
    onDropTile: (floor, section, row, col) => {
      const id = drag?.id;
      setDrag(null);
      if (!id) return;
      const here = section.tiles.find(p => p.it.id === id);
      if (here && here.row === row && here.col === col) return;
      propose({ kind: 'layout', moved: id, placements: dropPlacements(floor, id, section, row, col) });
    },
    onRenameZone: (zone, title) => propose({ kind: 'rename_zone', area_id: baseArea.id, zone, title }),
    onDropDevice: (target) => {
      const id = drag?.id;
      setDrag(null);
      if (id && target.location_id) propose({ kind: 'device_move', device_id: id, location_id: target.location_id });
    },
  } : null;

  // Device icons per desk/room (item id → kitStatus), once NetBox data is in.
  const kits = useMemo(() => {
    const out = {};
    for (const a of map?.areas || []) {
      for (const i of a.items) {
        const o = i.location_id && occ[i.location_id];
        if (o) out[i.id] = kitStatus(o.devices);
      }
    }
    return out;
  }, [map, occ]);

  const goArea = (slug) => {
    setAreaSlug(slug); setSelectedId(null);
    navigate(`inventory/map/${slug}`);
  };

  // Search: desk number/name, a person, or a device name — across all plans.
  const matches = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle || !map) return null;
    const hit = new Set();
    for (const a of map.areas) {
      for (const i of a.items) {
        const o = occ[i.location_id];
        if (i.kind === 'desk' && deskNo(i.label) === needle) { hit.add(i.id); continue; }
        const hay = [i.label, i.zone, ...(o?.people || []),
          ...(o?.devices || []).flatMap(d => [d.name, d.asset_tag, d.serial, d.type, d.manufacturer, d.role])]
          .filter(Boolean).join(' ').toLowerCase();
        if (needle.length > 1 && hay.includes(needle)) hit.add(i.id);
      }
    }
    return hit;
  }, [q, map, occ]);

  // Matches live on another plan only → switch to it.
  useEffect(() => {
    if (!matches?.size || !map || area?.items.some(i => matches.has(i.id))) return;
    const other = map.areas.find(a => a.items.some(i => matches.has(i.id)));
    if (other) setAreaSlug(other.slug);
  }, [matches]); // eslint-disable-line react-hooks/exhaustive-deps

  const onSearchKey = (e) => {
    if (e.key === 'Enter' && matches?.size && area) {
      const hits = area.items.filter(i => matches.has(i.id));
      if (hits.length === 1) setSelectedId(hits[0].id);
    }
    if (e.key === 'Escape') setQ('');
  };

  if (!map) return toast ? <Toast {...toast} onClose={() => setToast(null)} /> : null;
  if (!map.areas.length) {
    return <EmptyState icon={<Icon name="grid" size={40} />} title={tr('mapEmpty')} subtitle={tr('mapEmptyDesc')} />;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}
      {viewing && <DeviceDetailModal deviceId={viewing} canEdit={false} onClose={() => setViewing(null)} />}

      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        {map.areas.length > 1 && (
          <Tabs tabs={map.areas.map(a => ({ id: a.slug, label: a.name }))} active={areaSlug} onChange={goArea} />
        )}
        <div style={{ position: 'relative', flex: '1 1 220px', maxWidth: 320 }}>
          <span style={{ position: 'absolute', left: 9, top: 8, color: 'var(--text-muted)' }}><Icon name="search" size={15} /></span>
          <input
            value={q} onChange={e => setQ(e.target.value)} onKeyDown={onSearchKey} placeholder={tr('mapSearch')}
            style={{
              width: '100%', boxSizing: 'border-box', padding: '7px 10px 7px 30px', border: '1px solid var(--border)',
              borderRadius: 'var(--radius-sm)', fontSize: 13, background: 'var(--surface-alt)', color: 'var(--text)', outline: 'none',
            }}
          />
        </div>
        {matches && <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr('mapMatches').replace('{n}', matches.size)}</span>}
        <div style={{ flex: 1 }} />
        {occError && <span style={{ fontSize: 12, color: 'var(--warning)' }} title={occError}>{tr('mapNetboxDown')}</span>}
        <Button size="sm" variant="secondary" icon="clock" onClick={() => setDialog('log')}>{tr('mapLog')}</Button>
        {canEdit && (
          <Button size="sm" variant={editing ? 'primary' : 'secondary'} icon="edit"
            onClick={() => { setEditing(e => !e); setDrag(null); if (!editing) needLocations(); }}>
            {editing ? tr('mapEditDone') : tr('mapEdit')}
          </Button>
        )}
      </div>

      {(editing || changes.length > 0) && (
        <div style={{
          display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', padding: '8px 12px', fontSize: 12,
          border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)', background: 'var(--surface-alt)',
          color: 'var(--text-secondary)',
        }}>
          {editing && <span style={{ flex: '1 1 320px' }}>{tr('mapEditHint')}</span>}
          {changes.length > 0 && (
            <>
              <span style={{ color: 'var(--text)', fontWeight: 600 }}>{tr('mapPendingN').replace('{n}', changes.length)}</span>
              <Button size="sm" variant={canEdit ? 'primary' : 'secondary'} onClick={() => setDialog('review')}>
                {canEdit ? tr('mapReview') : tr('mapShow')}
              </Button>
            </>
          )}
        </div>
      )}

      <OfficeFloor area={area} occ={occ} kits={kits} matches={matches} selectedId={selectedId} onSelect={setSelectedId} ed={ed} />
      <SeatLegend />

      {selected && (
        <DetailPanel item={selected} info={occ[selected.location_id]} kit={kits[selected.id]} netboxUrl={map.netbox_url}
          onClose={() => setSelectedId(null)} onDevice={setViewing}
          edit={editing ? {
            changes, locations, propose,
            boundIds: new Set(map.areas.flatMap(a => a.items).map(i => i.location_id).filter(Boolean)),
            startDrag: (id) => setDrag({ type: 'device', id }), endDrag: () => setDrag(null),
          } : null} />
      )}

      {dialog === 'review' && (
        <ReviewDialog changes={changes} canDecide={canEdit} onClose={() => setDialog(null)}
          onDone={(msg) => { setDialog(null); setToast(msg); reloadAll(); }} />
      )}
      {dialog === 'log' && (
        <LogDialog canEdit={canEdit} onClose={() => setDialog(null)}
          onReverted={() => { setToast({ message: tr('mapRevertProposed'), type: 'success' }); loadChanges(); }} />
      )}
    </div>
  );
}

function SeatLegend() {
  const { t: tr } = useLang();
  const sw = (bg, border, dash) => (
    <span style={{ width: 16, height: 11, borderRadius: 3, background: bg, display: 'inline-block', border: `1.5px ${dash ? 'dashed' : 'solid'} ${border}` }} />
  );
  const item = (el, text) => <span style={{ display: 'inline-flex', gap: 5, alignItems: 'center' }}>{el}{text}</span>;
  return (
    <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 14, fontSize: 11, color: 'var(--text-muted)' }}>
      {item(sw('var(--surface-elevated)', 'var(--border-strong)'), tr('mapLegendPeople'))}
      {item(sw('var(--surface-alt)', 'var(--border-strong)'), tr('mapLegendDevices'))}
      {item(sw('var(--surface)', 'var(--border-strong)'), tr('mapLegendEmpty'))}
      {item(sw('transparent', 'var(--warning)', true), tr('mapUnbound'))}
    </div>
  );
}

function DetailPanel({ item, info, kit, netboxUrl, onClose, onDevice, edit }) {
  const { t: tr } = useLang();
  const [face, setFace] = useState('front');
  const [rackImg, setRackImg] = useState(null);
  const [rackErr, setRackErr] = useState(null);

  useEffect(() => {
    if (!item.rack_id) return undefined;
    let url = null;
    setRackImg(null); setRackErr(null);
    apiBlob(`/tools/office-map/racks/${item.rack_id}/elevation.svg?face=${face}`)
      .then(b => { url = URL.createObjectURL(b); setRackImg(url); })
      .catch(err => setRackErr(err.message));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [item.rack_id, face]);

  const devices = info?.devices || [];
  const people = info?.people || [];
  const kindLabel = { desk: tr('mapKindDesk'), room: tr('mapKindRoom'), rack: tr('mapKindRack') }[item.kind];

  return (
    <div style={{
      // A drawer over the right edge: the floor keeps its full width.
      // Below the sticky top bar (48px), above the assistant's button.
      position: 'fixed', top: 60, right: 16, bottom: 90, zIndex: 40,
      width: item.rack_id ? 380 : 330, maxWidth: 'calc(100vw - 32px)',
      background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 'var(--radius)',
      boxShadow: 'var(--shadow-lg)', padding: 16, display: 'flex', flexDirection: 'column', gap: 14,
      overflowY: 'auto', boxSizing: 'border-box',
    }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
        <div style={{ flex: 1 }}>
          <div className="t-eyebrow">{kindLabel}</div>
          <div style={{ fontSize: 20, fontWeight: 600, fontFamily: 'var(--font-mono)' }}>{item.label || tr('mapUnbound')}</div>
        </div>
        <button onClick={onClose} title={tr('close')} style={{ border: 'none', background: 'none', color: 'var(--text-muted)', cursor: 'pointer', padding: 2 }}>
          <Icon name="x" size={16} />
        </button>
      </div>

      {!item.location_id && (
        <div style={{ fontSize: 12, color: 'var(--warning)' }}>{item.note || tr('mapUnboundHint')}</div>
      )}

      {edit && <BindBox item={item} edit={edit} />}
      {edit && item.location_id && <RenameBox item={item} edit={edit} />}

      {item.location_id && item.kind === 'desk' && kit && (
        <div style={{ fontSize: 13, display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', color: 'var(--text-secondary)' }}>
            {KIT_SLOTS.filter(sl => kit.counts[sl]).map(sl => (
              <span key={sl} style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }} title={tr(`mapSlot_${sl}`)}>
                <DeviceGlyph slot={sl} size={15} />{kit.counts[sl] > 1 && <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}>{kit.counts[sl]}</span>}
              </span>
            ))}
          </div>
          {kit.state === 'none' && <div style={{ color: 'var(--text-muted)', fontSize: 12 }}>{tr('mapKitNone')}</div>}
        </div>
      )}

      {item.location_id && (
        <div>
          <div className="t-eyebrow" style={{ marginBottom: 4 }}>{tr('mapPeople')}</div>
          {people.length
            ? people.map(p => <div key={p} style={{ fontSize: 13, display: 'flex', gap: 6, alignItems: 'center', padding: '2px 0' }}><Icon name="user" size={13} />{p}</div>)
            : <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{info ? tr('mapNobody') : '…'}</div>}
        </div>
      )}

      {item.rack_id && (
        <div>
          <div style={{ display: 'flex', alignItems: 'center', marginBottom: 6 }}>
            <div className="t-eyebrow" style={{ flex: 1, marginBottom: 0 }}>{tr('mapRackElevation')}</div>
            <Tabs tabs={[{ id: 'front', label: tr('mapRackFront') }, { id: 'rear', label: tr('mapRackRear') }]} active={face} onChange={setFace} />
          </div>
          {rackErr && <div style={{ fontSize: 12, color: 'var(--warning)' }}>{rackErr}</div>}
          {rackImg && (
            <img src={rackImg} alt="" style={{
              display: 'block', margin: '0 auto', maxWidth: '100%', maxHeight: 420, background: '#fff', borderRadius: 'var(--radius-sm)',
            }} />
          )}
          {info && (() => {
            const loose = devices.filter(d => d.position == null);
            return loose.length > 0 && (
              <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 6 }}>
                {tr('mapRackLoose').replace('{n}', loose.length)}
              </div>
            );
          })()}
        </div>
      )}

      {item.location_id && (
        <div>
          <div className="t-eyebrow" style={{ marginBottom: 4 }}>
            {tr('mapDevices')}{info ? ` · ${devices.length}` : ''}
          </div>
          {!info && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>…</div>}
          {info && !devices.length && <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr('mapNoDevices')}</div>}
          <div style={{ display: 'flex', flexDirection: 'column' }}>
            {devices.map(d => {
              const move = edit?.changes.find(c => c.kind === 'device_move' && c.payload.device_id === d.id);
              return (
              <div key={d.id} style={{ borderBottom: '1px solid var(--border-light)', padding: '7px 2px' }}>
              <button onClick={() => onDevice(d.id)}
                draggable={!!edit} title={edit ? tr('mapDragDevice') : undefined}
                onDragStart={edit ? (e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', `device:${d.id}`); edit.startDrag(d.id); } : undefined}
                onDragEnd={edit ? edit.endDrag : undefined}
                style={{
                display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, textAlign: 'left', width: '100%',
                border: 'none', background: 'none', padding: 0,
                cursor: edit ? 'grab' : 'pointer', color: 'var(--text)', fontFamily: 'inherit',
              }}>
                <span style={{ fontSize: 13 }}>
                  <span style={{ color: 'var(--text-muted)' }}>{d.role || '—'}</span>{' '}
                  {[d.manufacturer, d.type].filter(Boolean).join(' ')}
                </span>
                <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {d.position != null && `U${d.position} · `}{[d.name, d.asset_tag].filter(Boolean).join(' · ')}
                  {d.holders?.length ? ` · ${d.holders.join(', ')}` : ''}
                </span>
              </button>
              {move && (
                <div style={{ fontSize: 11, color: 'var(--accent)', marginTop: 3 }}>
                  → {move.payload.after.location} · {tr('mapAwaiting')}
                </div>
              )}
              {edit && !move && (
                <LocationSelect locations={edit.locations} exclude={item.location_id} placeholder={tr('mapMoveTo')}
                  onPick={(id) => edit.propose({ kind: 'device_move', device_id: d.id, location_id: id })} />
              )}
              </div>
              );
            })}
          </div>
          {edit && edit.changes.filter(c => c.kind === 'device_move' && c.payload.after.location_id === item.location_id).map(c => (
            <div key={c.id} style={{ fontSize: 11, color: 'var(--accent)', padding: '6px 2px' }}>
              + {c.payload.device} ← {c.payload.before.location || tr('mapNoLocation')} · {tr('mapAwaiting')}
            </div>
          ))}
        </div>
      )}

      {item.location_id && netboxUrl && (
        <a href={`${netboxUrl}/dcim/locations/${item.location_id}/`} target="_blank" rel="noreferrer"
          style={{ fontSize: 12, color: 'var(--accent)', marginTop: 'auto' }}>
          {tr('mapOpenNetbox')}
        </a>
      )}
    </div>
  );
}

function LocationSelect({ locations, exclude, placeholder, onPick, style }) {
  return (
    <select value="" onChange={(e) => { if (e.target.value) onPick(Number(e.target.value)); }}
      disabled={!locations}
      style={{
        marginTop: 4, width: '100%', fontSize: 12, padding: '3px 6px', borderRadius: 'var(--radius-sm)',
        border: '1px solid var(--border)', background: 'var(--surface-alt)', color: 'var(--text-secondary)', ...style,
      }}>
      <option value="">{locations ? placeholder : '…'}</option>
      {(locations || []).filter(l => l.id !== exclude).map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
    </select>
  );
}

// Link an item to a NetBox location (or create one for it) — as a proposal.
function BindBox({ item, edit }) {
  const { t: tr } = useLang();
  const [name, setName] = useState((item.label || '').toLowerCase());
  const pending = edit.changes.find(c => (c.kind === 'bind' || c.kind === 'create_location') && c.payload.item_id === item.id);
  if (pending) {
    return (
      <div style={{ fontSize: 12, color: 'var(--accent)' }}>
        {pending.kind === 'create_location'
          ? tr('mapChgCreate').replace('{name}', pending.payload.name).replace('{parent}', pending.payload.parent || '—').replace('{item}', '')
          : `→ ${pending.payload.after.label || tr('mapChgUnlink')}`} · {tr('mapAwaiting')}
      </div>
    );
  }
  const free = (edit.locations || []).filter(l => !edit.boundIds.has(l.id));
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="t-eyebrow">{item.location_id ? tr('mapRelink') : tr('mapLinkTo')}</div>
      <LocationSelect locations={edit.locations && free} placeholder={tr('mapPickLocation')} style={{ marginTop: 0 }}
        onPick={(id) => edit.propose({ kind: 'bind', item_id: item.id, location_id: id })} />
      {!item.location_id && (
        <div style={{ display: 'flex', gap: 6 }}>
          <input value={name} onChange={e => setName(e.target.value)} placeholder="room-10"
            style={{
              flex: 1, minWidth: 0, fontSize: 12, padding: '4px 8px', borderRadius: 'var(--radius-sm)',
              border: '1px solid var(--border)', background: 'var(--surface-alt)', color: 'var(--text)', fontFamily: 'var(--font-mono)',
            }} />
          <Button size="sm" variant="secondary" disabled={!name.trim()}
            onClick={() => edit.propose({ kind: 'create_location', item_id: item.id, name: name.trim() })}>
            {tr('mapCreateLoc')}
          </Button>
        </div>
      )}
    </div>
  );
}

// Rename the NetBox location itself — a proposal, like every map edit.
function RenameBox({ item, edit }) {
  const { t: tr } = useLang();
  const [name, setName] = useState(item.label || '');
  useEffect(() => { setName(item.label || ''); }, [item.label]);
  const pending = edit.changes.find(c => c.kind === 'rename_location' && c.payload.item_id === item.id);
  if (pending) {
    return <div style={{ fontSize: 12, color: 'var(--accent)' }}>{pending.payload.before} → {pending.payload.after} · {tr('mapAwaiting')}</div>;
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="t-eyebrow">{tr('mapRenameLoc')}</div>
      <div style={{ display: 'flex', gap: 6 }}>
        <input value={name} onChange={e => setName(e.target.value)}
          style={{
            flex: 1, minWidth: 0, fontSize: 12, padding: '4px 8px', borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--border)', background: 'var(--surface-alt)', color: 'var(--text)', fontFamily: 'var(--font-mono)',
          }} />
        <Button size="sm" variant="secondary" disabled={!name.trim() || name.trim() === item.label}
          onClick={() => edit.propose({ kind: 'rename_location', item_id: item.id, name: name.trim() })}>
          {tr('mapRename')}
        </Button>
      </div>
    </div>
  );
}

const fmtWhen = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : '');

// One line per change, in the reader's language.
function describe(c, tr) {
  const p = c.payload;
  const thing = (kind, label) => `${{ desk: tr('mapKindDesk'), room: tr('mapKindRoom'), rack: tr('mapKindRack') }[kind] || ''} ${label ? itemTitle({ kind, label }) : '?'}`.trim();
  if (c.kind === 'layout') {
    const m = p.moves.find(x => x.item_id === p.moved) || p.moves[0];
    const from = m.before.zone || '—', to = m.after.zone || '—';
    return `${thing(m.kind, m.label)}: ${from === to ? tr('mapChgPlace').replace('{zone}', to) : `${from} → ${to}`}`;
  }
  if (c.kind === 'rename_zone') return tr('mapChgRenameZone').replace('{from}', p.before).replace('{to}', p.after);
  if (c.kind === 'rename_location') return tr('mapChgRenameLoc').replace('{from}', p.before).replace('{to}', p.after);
  if (c.kind === 'device_move') return `${p.device}: ${p.before.location || tr('mapNoLocation')} → ${p.after.location}`;
  if (c.kind === 'create_location') {
    return tr('mapChgCreate').replace('{name}', p.name).replace('{parent}', p.parent || '—')
      .replace('{item}', thing(p.kind, p.before.label));
  }
  return `${thing(p.kind, p.before.label)}: ${p.after.location_id ? `→ ${p.after.label}` : tr('mapChgUnlink')}`;
}
const writesNetbox = (c) => ['device_move', 'create_location', 'rename_location'].includes(c.kind);

function ChangeLine({ c, children, lead }) {
  const { t: tr } = useLang();
  return (
    <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '8px 0', borderBottom: '1px solid var(--border-light)' }}>
      {lead}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 13 }}>
          {describe(c, tr)}
          {writesNetbox(c) && <span style={{ marginLeft: 6, fontSize: 10, color: 'var(--warning)', fontWeight: 600 }}>NetBox</span>}
        </div>
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2 }}>
          {tr('mapByWhom').replace('{who}', c.proposed_by).replace('{when}', fmtWhen(c.proposed_at))}
          {c.decided_by && ` · ${tr(`mapStatus_${c.status}`)}: ${c.decided_by}, ${fmtWhen(c.decided_at)}`}
          {c.revert_of && ` · ${tr('mapUndoOf').replace('{n}', c.revert_of)}`}
        </div>
        {c.error && <div style={{ fontSize: 11, color: 'var(--danger)', marginTop: 2 }}>{c.error}</div>}
      </div>
      {children}
    </div>
  );
}

function ReviewDialog({ changes, canDecide, onClose, onDone }) {
  const { t: tr } = useLang();
  const [picked, setPicked] = useState(() => new Set(changes.map(c => c.id)));
  const [busy, setBusy] = useState(false);
  const toggle = (id) => setPicked(s => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const decide = async (approve) => {
    setBusy(true);
    try {
      const res = await api('/tools/office-map/changes/decide', { method: 'POST', body: JSON.stringify({ ids: [...picked], approve }) });
      const failed = res.filter(c => c.status === 'failed');
      onDone(failed.length
        ? { message: `${tr('mapSomeFailed').replace('{n}', failed.length)}: ${failed[0].error}`, type: 'error' }
        : { message: approve ? tr('mapApplied').replace('{n}', res.length) : tr('mapRejected').replace('{n}', res.length), type: 'success' });
    } catch (err) {
      onDone({ message: err.message, type: 'error' });
    }
  };
  return (
    <Overlay title={tr('mapPendingTitle')} onClose={onClose} maxWidth={640}>
      <div style={{ maxHeight: '60vh', overflowY: 'auto' }}>
        {!changes.length && <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>{tr('mapNothingPending')}</div>}
        {changes.map(c => (
          <ChangeLine key={c.id} c={c} lead={canDecide && (
            <input type="checkbox" checked={picked.has(c.id)} onChange={() => toggle(c.id)} style={{ marginTop: 3 }} />
          )} />
        ))}
      </div>
      {canDecide && changes.length > 0 && (
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 14 }}>
          <Button variant="secondary" disabled={busy || !picked.size} onClick={() => decide(false)}>{tr('mapReject')}</Button>
          <Button variant="primary" disabled={busy || !picked.size} onClick={() => decide(true)}>
            {tr('mapApprove').replace('{n}', picked.size)}
          </Button>
        </div>
      )}
    </Overlay>
  );
}

function LogDialog({ canEdit, onClose, onReverted }) {
  const { t: tr } = useLang();
  const [log, setLog] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => { api('/tools/office-map/changes?status=log').then(setLog).catch(e => setErr(e.message)); }, []);
  const revert = async (c) => {
    try {
      await api(`/tools/office-map/changes/${c.id}/revert`, { method: 'POST' });
      onReverted();
      onClose();
    } catch (e) { setErr(e.message); }
  };
  return (
    <Overlay title={tr('mapLog')} onClose={onClose} maxWidth={680}>
      {err && <div style={{ fontSize: 12, color: 'var(--danger)', marginBottom: 8 }}>{err}</div>}
      <div style={{ maxHeight: '65vh', overflowY: 'auto' }}>
        {log && !log.length && <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>{tr('mapLogEmpty')}</div>}
        {!log && !err && <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>…</div>}
        {(log || []).map(c => (
          <ChangeLine key={c.id} c={c} lead={(
            <span style={{
              fontSize: 10, fontWeight: 600, minWidth: 62, marginTop: 3, textTransform: 'uppercase', letterSpacing: 0.3,
              color: c.status === 'failed' ? 'var(--danger)' : c.status === 'rejected' ? 'var(--text-muted)' : 'var(--text-secondary)',
            }}>{tr(`mapStatus_${c.status}`)}</span>
          )}>
            {canEdit && c.status === 'applied' && (
              <Button size="sm" variant="secondary" onClick={() => revert(c)}>{tr('mapRevert')}</Button>
            )}
          </ChangeLine>
        ))}
      </div>
    </Overlay>
  );
}
