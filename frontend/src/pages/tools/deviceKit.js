// What makes a desk "complete", read from the NetBox roles of the devices in
// its location. Two kits count as complete:
//   laptop + docking station + 2 monitors
//   PC + 2 monitors
// Everything else on a desk (furniture, cables, cards…) is ignored here.

// NetBox role name (lower-case) → kit slot.
const ROLE_SLOTS = {
  monitor: 'monitor',
  laptop: 'laptop', notebook: 'laptop',
  'docking station': 'dock', dock: 'dock',
  pc: 'pc', desktop: 'pc', workstation: 'pc',
  tv: 'tv',
};

export const KIT_SLOTS = ['laptop', 'pc', 'dock', 'monitor', 'tv'];

export const kitSlot = (role) => ROLE_SLOTS[(role || '').trim().toLowerCase()] || null;

export function kitCounts(devices) {
  const c = { monitor: 0, laptop: 0, dock: 0, pc: 0, tv: 0 };
  for (const d of devices || []) {
    const s = kitSlot(d.role);
    if (s) c[s] += 1;
  }
  return c;
}

const LAPTOP_KIT = { laptop: 1, dock: 1, monitor: 2 };
const PC_KIT = { pc: 1, monitor: 2 };

const missingFor = (kit, c) => Object.entries(kit)
  .map(([slot, n]) => ({ slot, n: Math.max(0, n - (c[slot] || 0)) }))
  .filter(m => m.n > 0);

// {state: 'complete' | 'partial' | 'none', missing: [{slot, n}], counts}
// 'none' = no kit at all (an empty desk). A partial desk is compared with the
// kit it is closest to: a PC desk with the PC kit, anything else with the
// laptop kit.
export function kitStatus(devices) {
  const c = kitCounts(devices);
  if (!c.monitor && !c.laptop && !c.dock && !c.pc) return { state: 'none', missing: [], counts: c };
  const pc = missingFor(PC_KIT, c);
  const lap = missingFor(LAPTOP_KIT, c);
  if (!pc.length || !lap.length) return { state: 'complete', missing: [], counts: c };
  return { state: 'partial', missing: c.pc ? pc : lap, counts: c };
}

// Line icons on an 18×18 grid, stroke 1.75 — the same paths draw in the
// HTML views (<DeviceGlyph>) and on the canvas (Konva <Path data>).
export const GLYPHS = {
  monitor: 'M2.5 3.5h13v8.5h-13z M9 12v3 M6 15.5h6',
  laptop: 'M4 4.5h10v7H4z M2 14.5h14',
  dock: 'M3 6.5h12v6.5H3z M5.5 9.5h1 M8.5 9.5h1 M11.5 9.5h1',
  pc: 'M5.5 2.5h7v13h-7z M7.5 5h3 M7.5 7.5h3 M9 12.5v0.2',
  tv: 'M2 4h14v9H2z M6 16h6 M9 13v3',
};
