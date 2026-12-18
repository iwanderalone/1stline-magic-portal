import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, apiBlob } from '../../api';
import { EmptyState, Tabs, Toast } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';
import DeviceDetailModal from '../../components/DeviceDetailModal';
import OfficeFloor, { DeviceGlyph, deskNo } from './OfficeFloor';
import { KIT_SLOTS, kitStatus } from './deviceKit';

// Inventory → Map. Geometry comes from the portal (/tools/office-map), what is
// at each desk comes live from NetBox (/occupancy): a desk is a NetBox
// location, its devices are the devices in that location, "sits here" is
// their holders. Drawn by OfficeFloor: the office as it stands, squeezed.

export default function OfficeMapPanel({ subPath, navigate }) {
  const { t: tr } = useLang();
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

  const area = map?.areas.find(a => a.slug === areaSlug);
  const selected = area?.items.find(i => i.id === selectedId) || null;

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
      </div>

      <OfficeFloor area={area} occ={occ} kits={kits} matches={matches} selectedId={selectedId} onSelect={setSelectedId} />
      <SeatLegend />

      {selected && (
        <DetailPanel item={selected} info={occ[selected.location_id]} kit={kits[selected.id]} netboxUrl={map.netbox_url}
          onClose={() => setSelectedId(null)} onDevice={setViewing} />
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

function DetailPanel({ item, info, kit, netboxUrl, onClose, onDevice }) {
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
      position: 'fixed', top: 16, right: 16, bottom: 16, zIndex: 40,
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
          {rackImg && <img src={rackImg} alt="" style={{ width: '100%', background: '#fff', borderRadius: 'var(--radius-sm)' }} />}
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
            {devices.map(d => (
              <button key={d.id} onClick={() => onDevice(d.id)} style={{
                display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, textAlign: 'left',
                border: 'none', borderBottom: '1px solid var(--border-light)', background: 'none', padding: '7px 2px',
                cursor: 'pointer', color: 'var(--text)', fontFamily: 'inherit',
              }}>
                <span style={{ fontSize: 13 }}>
                  <span style={{ color: 'var(--text-muted)' }}>{d.role || '—'}</span>{' '}
                  {[d.manufacturer, d.type].filter(Boolean).join(' ')}
                </span>
                <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {[d.name, d.asset_tag].filter(Boolean).join(' · ')}
                  {d.holders?.length ? ` · ${d.holders.join(', ')}` : ''}
                </span>
              </button>
            ))}
          </div>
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
