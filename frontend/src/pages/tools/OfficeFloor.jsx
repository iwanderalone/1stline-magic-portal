import { useEffect, useMemo, useRef, useState } from 'react';
import { useLang } from '../../components/LangContext';
import { GLYPHS, KIT_SLOTS } from './deviceKit';
import { LAYOUTS } from './officeLayouts';
import { Icon } from '../../components/Icons';

// The office as it stands, squeezed: groups of desks placed where they are on
// the floor (officeLayouts.js), rooms drawn as walls around their desks, the
// desks of a group on a tidy grid that keeps their rows and columns.

export function DeviceGlyph({ slot, size = 12, color = 'currentColor' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 18 18" fill="none" stroke={color} strokeWidth="1.75"
      strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
      <path d={GLYPHS[slot]} />
    </svg>
  );
}

export const deskNo = (label) => (label || '').replace(/^desk-0*/i, '');
export const shortName = (full) => {
  const parts = (full || '').trim().split(/\s+/);
  return parts.length > 1 ? `${parts[0]} ${parts[parts.length - 1][0]}.` : parts[0] || '';
};
export const itemTitle = (it) => {
  if (!it.label) return '?';
  if (it.kind === 'desk') return deskNo(it.label);
  if (it.kind === 'rack') return it.label.replace(/^rack-0*/i, 'Rack ');
  return it.label.replace(/^room-0*/i, 'Room ');
};

const norm = (t) => t.toLowerCase().replace(/\b0+(\d)/g, '$1');
const TILE_W = 84, TILE_H = 58, GAP = 6;
const ROW_TOL = 80;    // board units: desks whose centres are this close share a row
const COL_TOL = 100;   // … or a column

// Values → index of the cluster each falls in (sorted, split at gaps > tol).
function clusterIndex(values, tol) {
  const sorted = [...new Set(values)].sort((a, b) => a - b);
  const index = new Map();
  let k = -1, prev = -Infinity;
  for (const v of sorted) {
    if (v - prev > tol) k += 1;
    index.set(v, k);
    prev = v;
  }
  return index;
}

// Desks (and racks) of one section → [{it, row, col}] on a regular grid that
// keeps the board's rows and columns. Should two land on one cell, each row
// is simply packed left to right instead.
export function tidyGrid(items) {
  // Placed by hand on the map (every desk of a moved group gets a place).
  if (items.length && items.every(i => i.grid_row != null && i.grid_col != null)) {
    return items.map(it => ({ it, row: it.grid_row, col: it.grid_col }));
  }
  const cx = (i) => i.x + i.w / 2, cy = (i) => i.y + i.h / 2;
  const rows = clusterIndex(items.map(cy), ROW_TOL);
  const cols = clusterIndex(items.map(cx), COL_TOL);
  const placed = items.map(it => ({ it, row: rows.get(cy(it)), col: cols.get(cx(it)) }));
  const cells = new Set(placed.map(p => `${p.row}:${p.col}`));
  if (cells.size === placed.length) return placed;
  const byRow = new Map();
  for (const p of placed.sort((a, b) => cx(a.it) - cx(b.it))) {
    const n = byRow.get(p.row) || 0;
    byRow.set(p.row, n + 1);
    p.col = n;
  }
  return placed;
}

// The plan's layout resolved against its items: [{row, col, span, sections}],
// each section {key, title, room, tiles}. Whatever the layout does not name
// lands in a last row, one section per zone.
export function buildFloor(area) {
  const spec = LAYOUTS[area.slug] || { cols: 1, cells: [] };
  const titles = area.zone_titles || {};
  const titleOf = (z) => titles[z] || z;
  const byLabel = new Map(area.items.filter(i => i.label).map(i => [i.label.toLowerCase(), i]));
  const claimed = new Set();
  const ownItems = (s) => s.items.map(l => byLabel.get(l.toLowerCase()))
    .filter(it => it && (!s.zone || it.zone === s.zone));
  // Sections listing their items claim them first, so a zone section skips them.
  for (const c of spec.cells) {
    for (const s of c.sections) {
      if (typeof s === 'object') for (const it of ownItems(s)) claimed.add(it.id);
    }
  }
  const take = (pred) => {
    const out = area.items.filter(i => !claimed.has(i.id) && pred(i));
    out.forEach(i => claimed.add(i.id));
    return out;
  };
  // zone = what a desk dropped here takes; null = not a drop target.
  const section = (key, title, items, zone) => {
    const room = items.find(i => i.kind === 'room') || null;
    const tiles = tidyGrid(items.filter(i => i.kind !== 'room'));
    return { key, title, room, tiles, zone };
  };

  const cells = spec.cells.map(c => ({
    ...c,
    sections: c.sections.map((s, n) => (typeof s === 'object'
      ? section(`${c.row}.${c.col}.${n}`, s.title || null, ownItems(s), null)
      : section(s, titleOf(s), take(i => i.zone === s), s)))
      .filter(s => s.tiles.length || s.room),
  }));

  const left = area.items.filter(i => !claimed.has(i.id));
  if (left.length) {
    const zones = new Map();
    for (const i of left) {
      const z = i.zone || '';
      if (!zones.has(z)) zones.set(z, []);
      zones.get(z).push(i);
    }
    const lastRow = Math.max(0, ...cells.map(c => c.row)) + 1;
    cells.push({
      row: lastRow, col: 1, span: spec.cols,
      sections: [...zones].map(([z, items]) => section(`rest:${z}`, z ? titleOf(z) : null, items, z || null)),
    });
  }
  return { cols: spec.cols, cells };
}

// Where a dragged desk lands → the placements to propose: every desk of the
// target group (and of the group it left) gets an explicit place, rows and
// columns left empty are closed up.
export function dropPlacements(floor, itemId, target, row, col) {
  const all = floor.cells.flatMap(c => c.sections);
  const source = all.find(s => s.tiles.some(p => p.it.id === itemId));
  const compact = (tiles) => {
    const rows = [...new Set(tiles.map(p => p.row))].sort((a, b) => a - b);
    const cols = [...new Set(tiles.map(p => p.col))].sort((a, b) => a - b);
    return tiles.map(p => ({ ...p, row: rows.indexOf(p.row), col: cols.indexOf(p.col) }));
  };
  const out = [];
  const into = compact([
    ...target.tiles.filter(p => p.it.id !== itemId),
    { it: { id: itemId }, row, col },
  ]);
  for (const p of into) out.push({ item_id: p.it.id, zone: target.zone, row: p.row, col: p.col });
  if (source && source !== target) {
    for (const p of compact(source.tiles.filter(q => q.it.id !== itemId))) {
      out.push({ item_id: p.it.id, row: p.row, col: p.col });
    }
  }
  return out;
}

// ed (edit mode, admins/managers): {drag, setDrag, onDropTile(section, row, col),
// onDropDevice(item), onRenameZone(zone, title), pending: Set of item ids a pending change touches}.
export default function OfficeFloor({ area, occ, kits, matches, selectedId, onSelect, ed = null }) {
  const { t: tr } = useLang();
  const floor = useMemo(() => buildFloor(area), [area]);
  const firstHit = useRef(null);

  useEffect(() => {
    if (matches?.size) firstHit.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [matches]);
  let hitMarked = false;
  const markFirst = (id) => {
    if (hitMarked || !matches?.has(id)) return undefined;
    hitMarked = true;
    return firstHit;
  };
  const edFloor = ed && { ...ed, floor };

  const cell = (c, style) => (
    <div key={`${c.row}.${c.col}`} style={{ display: 'flex', flexWrap: 'wrap', gap: 14, alignItems: 'flex-start', ...style }}>
      {c.sections.map(s => (
        <Section key={s.key} s={s} occ={occ} kits={kits} matches={matches} selectedId={selectedId}
          onSelect={onSelect} markFirst={markFirst} tr={tr} ed={edFloor} />
      ))}
    </div>
  );
  // A row across the whole office (the south wing) is laid out on its own:
  // inside the grid its width would stretch the columns above it.
  const blocks = [];
  for (const c of [...floor.cells].sort((a, b) => a.row - b.row || a.col - b.col)) {
    const full = (c.span || 1) >= floor.cols && floor.cols > 1;
    const last = blocks[blocks.length - 1];
    if (full) blocks.push({ full: true, cells: [c] });
    else if (last && !last.full) last.cells.push(c);
    else blocks.push({ full: false, cells: [c] });
  }

  return (
    <div style={{ overflowX: 'auto', paddingBottom: 4, display: 'flex', flexDirection: 'column', gap: 14, userSelect: ed ? 'none' : undefined }}>
      {blocks.map((b, n) => (b.full ? cell(b.cells[0], {}) : (
        <div key={n} style={{
          display: 'grid', gridTemplateColumns: `repeat(${floor.cols}, max-content)`, gap: 14,
          alignItems: 'start', width: 'max-content',
        }}>
          {b.cells.map(c => cell(c, { gridRow: c.row, gridColumn: `${c.col} / span ${c.span || 1}` }))}
        </div>
      )))}
    </div>
  );
}

// Drag payloads: a desk being moved on the plan, or a device to another desk.
const isDrag = (ed, type) => ed?.drag?.type === type;

function Section({ s, occ, kits, matches, selectedId, onSelect, markFirst, tr, ed }) {
  const { room } = s;
  const title = s.title === 'Not linked yet' ? tr('mapNotLinkedGroup') : s.title;
  const [renaming, setRenaming] = useState(null);   // the title being typed
  // While a desk is dragged, a droppable group shows its free cells plus one
  // more row and column to grow into.
  const slots = isDrag(ed, 'item') && s.zone;
  const nCols = Math.max(1, ...s.tiles.map(p => p.col + 1)) + (slots ? 1 : 0);
  const nRows = Math.max(1, ...s.tiles.map(p => p.row + 1)) + (slots ? 1 : 0);
  const taken = new Set(s.tiles.filter(p => p.it.id !== ed?.drag?.id).map(p => `${p.row}:${p.col}`));
  const free = [];
  if (slots) for (let r = 0; r < nRows; r++) for (let c = 0; c < nCols; c++) if (!taken.has(`${r}:${c}`)) free.push([r, c]);

  const grid = (s.tiles.length > 0 || slots) && (
    <div style={{
      display: 'grid', gridTemplateColumns: `repeat(${nCols}, ${TILE_W}px)`,
      gridTemplateRows: `repeat(${nRows}, ${TILE_H}px)`, gap: GAP,
    }}>
      {free.map(([r, c]) => (
        <Slot key={`f${r}.${c}`} row={r} col={c} onDrop={() => ed.onDropTile(ed.floor, s, r, c)} />
      ))}
      {s.tiles.map(({ it, row, col }) => (
        <Tile key={it.id} it={it} info={occ[it.location_id]} kit={kits[it.id]} row={row} col={col}
          selected={it.id === selectedId} hit={!!matches?.has(it.id)} dim={!!matches && !matches.has(it.id)}
          onSelect={onSelect} innerRef={markFirst(it.id)} ed={ed} />
      ))}
    </div>
  );

  // Desks standing on their own: no frame, an optional caption.
  if (!room && !title) {
    return <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>{grid}</div>;
  }

  const roomOn = room && (room.id === selectedId || matches?.has(room.id));
  const dimAll = matches && !(room && matches.has(room.id)) && !s.tiles.some(p => matches.has(p.it.id));
  const roomInfo = room && occ[room.location_id];
  const roomGlyphs = room ? KIT_SLOTS.filter(sl => kits[room.id]?.counts?.[sl]) : [];
  const roomName = room ? itemTitle(room) : '';
  const roomDrop = room && isDrag(ed, 'device') && room.location_id;
  const roomPending = room && ed?.pending?.has(room.id);
  const header = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 1, minWidth: 0 }}>
      <span style={{ fontSize: 13, fontWeight: 600, lineHeight: 1.25, overflowWrap: 'anywhere' }}>{title || roomName}</span>
      {room && (
        <span style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 11, color: 'var(--text-muted)' }}>
          {title && norm(title) !== norm(roomName) && <span style={{ fontFamily: 'var(--font-mono)', whiteSpace: 'nowrap' }}>{roomName}</span>}
          {!room.location_id && <span style={{ color: 'var(--warning)' }}>{tr('mapUnbound')}</span>}
          {roomGlyphs.map(sl => (
            <span key={sl} style={{ display: 'inline-flex', alignItems: 'center', gap: 1 }} title={tr(`mapSlot_${sl}`)}>
              <DeviceGlyph slot={sl} size={11} />
              {kits[room.id].counts[sl] > 1 && <span style={{ fontFamily: 'var(--font-mono)', fontSize: 9 }}>{kits[room.id].counts[sl]}</span>}
            </span>
          ))}
          {roomInfo && !roomGlyphs.length && roomInfo.devices?.length > 0 && tr('mapDevicesN').replace('{n}', roomInfo.devices.length)}
        </span>
      )}
    </div>
  );

  const commitRename = () => {
    const v = (renaming || '').trim();
    setRenaming(null);
    if (v && v !== (s.title || '')) ed.onRenameZone(s.zone, v);
  };
  const renameBox = renaming !== null && (
    <input autoFocus value={renaming} onChange={e => setRenaming(e.target.value)}
      onKeyDown={(e) => { if (e.key === 'Enter') commitRename(); if (e.key === 'Escape') setRenaming(null); }}
      onBlur={commitRename} onClick={e => e.stopPropagation()}
      style={{
        fontSize: 13, fontWeight: 600, padding: '2px 6px', borderRadius: 4, border: '1px solid var(--accent)',
        background: 'var(--surface-alt)', color: 'var(--text)', fontFamily: 'inherit', width: '100%', boxSizing: 'border-box',
      }} />
  );
  const pencil = ed && s.zone && renaming === null && (
    <button title={tr('mapRenameGroup')} onClick={(e) => { e.stopPropagation(); setRenaming(s.title || ''); }} style={{
      border: 'none', background: 'none', padding: 2, cursor: 'pointer', color: 'var(--text-muted)', display: 'inline-flex', flexShrink: 0,
    }}><Icon name="edit" size={12} /></button>
  );

  return (
    <section style={{
      // A room has walls; an open-space group is just a patch of floor.
      border: room ? `2px ${roomPending ? 'dashed' : 'solid'} ${roomOn || roomPending ? 'var(--accent)' : 'var(--border-strong)'}` : '1px solid var(--border-light)',
      background: room ? 'var(--surface)' : 'var(--surface-alt)',
      borderRadius: room ? 6 : 'var(--radius)',
      boxShadow: roomOn ? '0 0 0 3px var(--accent-glow)' : 'none',
      padding: '10px 12px 12px', minWidth: room ? 150 : undefined, width: 'min-content',
      display: 'flex', flexDirection: 'column', gap: 8, boxSizing: 'border-box',
      opacity: dimAll ? 0.35 : 1, transition: 'opacity var(--dur-fast) ease',
    }}>
      {renameBox || (
      <div style={{ display: 'flex', gap: 4, alignItems: 'flex-start' }}>
      {room ? (
        <DropButton innerRef={markFirst(room.id)} onClick={() => onSelect(room.id)} accept={roomDrop}
          onDrop={() => ed.onDropDevice(room)} style={{
            border: 'none', background: 'none', padding: 0, margin: 0, textAlign: 'left', cursor: 'pointer',
            color: 'var(--text)', fontFamily: 'inherit', flex: 1, borderRadius: 4,
          }}>{header}</DropButton>
      ) : <div style={{ flex: 1 }}>{header}</div>}
      {pencil}
      </div>
      )}
      {grid}
    </section>
  );
}

// An empty cell a dragged desk can land in.
function Slot({ row, col, onDrop }) {
  const [over, setOver] = useState(false);
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); onDrop(); }}
      style={{
        gridRow: row + 1, gridColumn: col + 1, borderRadius: 7,
        border: `1.5px dashed ${over ? 'var(--accent)' : 'var(--border)'}`,
        background: over ? 'var(--accent-light)' : 'transparent',
      }}
    />
  );
}

// A button that also takes a dropped device while `accept` is on.
function DropButton({ accept, onDrop, innerRef, style, children, ...props }) {
  const [over, setOver] = useState(false);
  return (
    <button ref={innerRef} {...props}
      onDragOver={accept ? (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; setOver(true); } : undefined}
      onDragLeave={accept ? () => setOver(false) : undefined}
      onDrop={accept ? (e) => { e.preventDefault(); setOver(false); onDrop(); } : undefined}
      style={{ ...style, ...(over ? { outline: '2px solid var(--accent)', outlineOffset: 2, background: 'var(--accent-light)' } : {}) }}>
      {children}
    </button>
  );
}

function Tile({ it, info, kit, row, col, selected, hit, dim, onSelect, innerRef, ed }) {
  const people = info?.people || [];
  const nDev = info?.devices?.length || 0;
  const unbound = !it.location_id;
  const name = people.length ? shortName(people[0]) + (people.length > 1 ? ` +${people.length - 1}` : '') : '';
  const glyphs = KIT_SLOTS.filter(sl => kit?.counts?.[sl]);
  const busy = people.length || nDev;
  const pending = ed?.pending?.has(it.id);
  const dragged = isDrag(ed, 'item') && ed.drag.id === it.id;
  const bg = selected || hit ? 'var(--accent-light)'
    : it.kind === 'rack' ? 'var(--surface-sunken)'
    : people.length ? 'var(--surface-elevated)'
    : nDev ? 'var(--surface-alt)' : 'var(--surface)';
  const border = selected || hit || pending ? 'var(--accent)' : unbound ? 'var(--warning)' : 'var(--border-strong)';

  return (
    <DropButton innerRef={innerRef} onClick={() => onSelect(it.id)}
      accept={isDrag(ed, 'device') && !!it.location_id} onDrop={() => ed.onDropDevice(it)}
      draggable={!!ed}
      onDragStart={ed ? (e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', `item:${it.id}`); ed.setDrag({ type: 'item', id: it.id }); } : undefined}
      onDragEnd={ed ? () => ed.setDrag(null) : undefined}
      style={{
        gridRow: row + 1, gridColumn: col + 1, boxSizing: 'border-box', padding: '3px 4px',
        borderRadius: 7, border: `${selected || hit ? 2 : 1}px ${unbound || pending ? 'dashed' : 'solid'} ${border}`,
        background: bg, color: 'var(--text)', cursor: ed ? 'grab' : 'pointer', fontFamily: 'inherit',
        opacity: dragged ? 0.4 : dim ? 0.35 : 1,
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 2,
        overflow: 'hidden', boxShadow: selected ? '0 0 0 3px var(--accent-glow)' : 'none',
        transition: 'box-shadow var(--dur-fast) ease, background var(--dur-fast) ease',
      }}>
      <span style={{
        fontFamily: 'var(--font-mono)', fontSize: 13, lineHeight: 1.1, whiteSpace: 'nowrap',
        fontWeight: busy || it.kind === 'rack' ? 600 : 400,
        color: busy || it.kind === 'rack' ? 'var(--text)' : 'var(--text-muted)',
      }}>{itemTitle(it)}</span>
      {name && (
        <span style={{
          fontSize: 10.5, color: 'var(--text-secondary)', lineHeight: 1.15, maxWidth: '100%',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{name}</span>
      )}
      {glyphs.length > 0 && (
        <span style={{ display: 'flex', gap: 3, alignItems: 'center', color: 'var(--text-secondary)', lineHeight: 1 }}>
          {glyphs.map(sl => (
            <span key={sl} style={{ display: 'inline-flex', alignItems: 'center' }}>
              <DeviceGlyph slot={sl} size={11} />
              {kit.counts[sl] > 1 && <span style={{ fontSize: 9, fontFamily: 'var(--font-mono)' }}>{kit.counts[sl]}</span>}
            </span>
          ))}
        </span>
      )}
    </DropButton>
  );
}
