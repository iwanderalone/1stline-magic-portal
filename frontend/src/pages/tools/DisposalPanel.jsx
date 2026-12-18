import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, apiBlob } from '../../api';
import { Button, Toast } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';
import { DevicePicker } from '../../components/NetboxPicker';

// Accounting's Asset Disposal Form: one PDF per device, numbered
// <Dept>_<Year>_NNNN, the device's NetBox status goes to "failed"
// (never deleted). #inventory/disposal[/devices/1,2].

const DEPTS = ['IT', 'OM', 'BS'];
const REASONS = ['obsolete', 'damaged', 'eol', 'replacement', 'lost'];
const METHODS = ['sale', 'recycling', 'scrap', 'return', 'destruction'];
const ASSET_KEYS = ['asset_name', 'asset_tag', 'serial', 'category', 'manufacturer', 'location',
  'invoice_no', 'supplier', 'date_acquired', 'purchase_cost'];
// The form prints in Helvetica: Latin-1 / Windows-1252 only.
const LATIN = /^[\u0000-ÿ–—‘’“”…€]*$/;
// Past this the PDF field cannot hold the text even at its smallest size.
const MAX_LEN = 48;
const tooLong = (v) => (v || '').length > MAX_LEN;

function todayLocal() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

async function download(rec) {
  const blob = await apiBlob(`/tools/inventory/disposals/${rec.id}/form.pdf`);
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${rec.ref_no}.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

const MONO = { fontFamily: 'var(--font-mono)' };
const CTL = {
  width: '100%', boxSizing: 'border-box', padding: '7px 10px', borderRadius: 'var(--radius-sm)',
  border: '1px solid var(--border)', background: 'var(--surface)', color: 'var(--text)', fontSize: 13, fontFamily: 'inherit',
};

function Choice({ name, options, value, onChange, other, onOther, labelOf }) {
  const { t: tr } = useLang();
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {options.map(o => {
          const on = value === o;
          return (
            <button key={o} type="button" onClick={() => onChange(on ? null : o)} style={{
              padding: '6px 12px', borderRadius: 'var(--radius-pill)', fontSize: 13, fontFamily: 'inherit', cursor: 'pointer',
              border: `1px solid ${on ? 'var(--accent)' : 'var(--border)'}`,
              background: on ? 'var(--accent-light)' : 'var(--surface)', color: 'var(--text)',
            }}>{labelOf(o)}</button>
          );
        })}
      </div>
      <input style={CTL} name={name} value={other} onChange={e => onOther(e.target.value)} placeholder={tr('dspOther')} />
    </div>
  );
}

/** Forms written so far: pending ones wait for the signed scan (and can be
 *  cancelled — NetBox status goes back), signed ones are done. */
function FormList({ reloadKey, onToast, onChanged }) {
  const { lang, t: tr } = useLang();
  const [items, setItems] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [showAll, setShowAll] = useState(false);

  const load = useCallback(() => api('/tools/inventory/disposals?limit=200')
    .then(d => setItems(d || [])).catch(() => setItems([])), []);
  useEffect(() => { load(); }, [load, reloadKey]);

  const run = async (rec, fn, okMsg) => {
    setBusyId(rec.id);
    try { await fn(); if (okMsg) onToast({ message: okMsg, type: 'success' }); load(); onChanged?.(); }
    catch (err) { onToast({ message: err.message, type: 'error' }); }
    finally { setBusyId(null); }
  };
  const upload = (rec, file) => file && run(rec, () => {
    const fd = new FormData();
    fd.append('file', file);
    return api(`/tools/inventory/disposals/${rec.id}/signed`, { method: 'POST', body: fd });
  }, tr('dspSignedUploaded'));
  const cancel = (rec) => {
    if (!window.confirm(tr('dspCancelConfirm').replace('{ref}', rec.ref_no).replace('{status}', rec.prev_status || '—'))) return;
    run(rec, () => api(`/tools/inventory/disposals/${rec.id}`, { method: 'DELETE' }), tr('dspCancelled'));
  };

  if (!items?.length) return null;
  const pending = items.filter(r => r.status === 'pending');
  const signed = items.filter(r => r.status !== 'pending');
  const shown = [...pending, ...(showAll ? signed : signed.slice(0, 5))];
  const fmt = (iso) => new Date(iso).toLocaleDateString(lang === 'ru' ? 'ru-RU' : 'en-GB');

  return (
    <div style={{
      border: '1px solid var(--border)', borderLeft: pending.length ? '3px solid var(--warning)' : '1px solid var(--border)',
      borderRadius: 'var(--radius-sm)', background: 'var(--surface)', display: 'flex', flexDirection: 'column',
    }}>
      <div style={{ padding: '10px 14px', fontSize: 13, fontWeight: 600 }}>
        {pending.length ? tr('dspPendingTitle').replace('{n}', pending.length) : tr('dspListTitle')}
      </div>
      {shown.map(rec => (
        <div key={rec.id} style={{
          display: 'grid', gridTemplateColumns: 'minmax(0,1fr) auto', gap: 10, alignItems: 'center',
          padding: '9px 14px', borderTop: '1px solid var(--border-light)',
        }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>
              <span style={MONO}>{rec.ref_no}</span>
              <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 400 }}>
                {' '}· {fmt(rec.created_at)}{rec.created_by ? ` · ${rec.created_by}` : ''}
                {rec.status === 'pending' && <span style={{ color: 'var(--warning)' }}> · {tr('dspAwaitingSigned')}</span>}
              </span>
            </div>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {[rec.device.asset_tag && `#${rec.device.asset_tag}`, rec.device.label, rec.device.serial && `S/N ${rec.device.serial}`].filter(Boolean).join(' · ')}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <Button variant="ghost" size="sm" icon="fileText" disabled={busyId === rec.id}
              onClick={() => download(rec).catch(err => onToast({ message: err.message, type: 'error' }))}>PDF</Button>
            {rec.signed_url && <a href={rec.signed_url} target="_blank" rel="noreferrer" className="btn btn-ghost btn-sm">{tr('dspSigned')} ↗</a>}
            {rec.status === 'pending' && <>
              <Button variant="ghost" size="sm" disabled={busyId === rec.id} onClick={() => cancel(rec)}>{tr('hoCancel')}</Button>
              <label className="btn btn-secondary btn-sm" style={{ cursor: busyId === rec.id ? 'wait' : 'pointer' }}>
                <Icon name="paperclip" size={13} /> {busyId === rec.id ? '…' : tr('hoUploadSigned')}
                <input type="file" accept=".pdf,.png,.jpg,.jpeg" style={{ display: 'none' }} disabled={busyId === rec.id}
                  onChange={e => { upload(rec, e.target.files?.[0]); e.target.value = ''; }} />
              </label>
            </>}
          </div>
        </div>
      ))}
      {signed.length > 5 && (
        <button onClick={() => setShowAll(s => !s)} style={{
          border: 'none', borderTop: '1px solid var(--border-light)', background: 'none', padding: '8px 14px',
          textAlign: 'left', fontSize: 12, color: 'var(--accent)', cursor: 'pointer', fontFamily: 'inherit',
        }}>{showAll ? tr('dspShowLess') : tr('dspShowAll').replace('{n}', signed.length)}</button>
      )}
    </div>
  );
}

/** Section 1 for one device, read from NetBox and correctable before writing. */
function AssetCard({ device, prefill, values, onChange }) {
  const { t: tr } = useLang();
  const [open, setOpen] = useState(false);
  if (!prefill) return (
    <div style={{ fontSize: 12, color: 'var(--text-muted)', padding: '8px 11px' }}>{device.device_type?.display || device.name} …</div>
  );
  const v = { ...prefill.asset, ...values };
  const bad = ASSET_KEYS.filter(k => !LATIN.test(v[k] || ''));
  const blank = ['invoice_no', 'supplier', 'date_acquired', 'purchase_cost'].filter(k => !v[k]);
  const long = ASSET_KEYS.filter(k => tooLong(v[k]));
  return (
    <div style={{ padding: '9px 11px', display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'baseline', flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13, fontWeight: 500 }}>{v.asset_name || '—'}</span>
        <span style={{ fontSize: 11, color: 'var(--text-muted)', ...MONO }}>
          {[v.asset_tag && `#${v.asset_tag}`, v.serial && `S/N ${v.serial}`].filter(Boolean).join(' · ')}
        </span>
        {prefill.device_status === 'failed' && <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tr('dspAlreadyFailed')}</span>}
        <button type="button" onClick={() => setOpen(o => !o)} style={{
          marginLeft: 'auto', border: 'none', background: 'none', color: 'var(--accent)', fontSize: 12, cursor: 'pointer', fontFamily: 'inherit',
        }}>{open ? tr('dspHideDetails') : tr('dspEditDetails')}</button>
      </div>
      {prefill.open_ref_no && <div style={{ fontSize: 12, color: 'var(--danger)' }}>{tr('dspAlreadyHas').replace('{ref}', prefill.open_ref_no)}</div>}
      {!open && blank.length > 0 && (
        <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tr('dspBlank')}: {blank.map(k => tr(`dspF_${k}`)).join(', ')}</div>
      )}
      {bad.length > 0 && <div style={{ fontSize: 12, color: 'var(--warning)' }}>{tr('dspLatin')}: {bad.map(k => tr(`dspF_${k}`)).join(', ')}</div>}
      {long.length > 0 && <div style={{ fontSize: 12, color: 'var(--warning)' }}>{tr('dspTooLong').replace('{n}', MAX_LEN)}: {long.map(k => tr(`dspF_${k}`)).join(', ')}</div>}
      {open && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 8 }}>
          {ASSET_KEYS.map(k => (
            <label key={k} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tr(`dspF_${k}`)}</span>
              <input style={{ ...CTL, borderColor: tooLong(v[k]) || !LATIN.test(v[k] || '') ? 'var(--warning)' : 'var(--border)' }}
                value={v[k] || ''} onChange={e => onChange({ ...values, [k]: e.target.value })} />
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

export default function DisposalPanel({ subPath, user }) {
  const { t: tr } = useLang();
  const [toast, setToast] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [picked, setPicked] = useState([]);
  const [prefills, setPrefills] = useState({});      // device id → {asset, next_ref_no, device_status, open_ref_no}
  const [edits, setEdits] = useState({});            // device id → corrected section-1 values
  const [dept, setDept] = useState(() => { try { return localStorage.getItem('disposalDept') || 'IT'; } catch { return 'IT'; } });
  const [reason, setReason] = useState(null);
  const [reasonOther, setReasonOther] = useState('');
  const [method, setMethod] = useState(null);
  const [methodOther, setMethodOther] = useState('');
  const latinName = LATIN.test(user?.display_name || '') ? (user?.display_name || '') : '';
  const [custodian, setCustodian] = useState(latinName);
  const [custodianDept, setCustodianDept] = useState('IT');
  const [saving, setSaving] = useState(false);

  // #inventory/disposal/devices/1,2 — from a device's card.
  useEffect(() => {
    const [kind, ids] = (subPath || '').split('/');
    if (kind !== 'devices' || !ids) return;
    Promise.all(ids.split(',').map(Number).filter(Boolean).map(id => api(`/tools/inventory/devices/${id}`).catch(() => null)))
      .then(ds => setPicked(ds.filter(Boolean)));
  }, [subPath]);

  // Section 1 + the next number, per picked device (and again when the department changes).
  useEffect(() => {
    let live = true;
    Promise.all(picked.map(d => api(`/tools/inventory/disposals/prefill?device_id=${d.id}&dept=${dept}`)
      .then(p => [d.id, p]).catch(() => [d.id, null])))
      .then(rows => { if (live) setPrefills(Object.fromEntries(rows)); });
    return () => { live = false; };
  }, [picked, dept, reloadKey]);

  const setDeptKeep = (d) => { setDept(d); try { localStorage.setItem('disposalDept', d); } catch { /* private mode */ } };
  const firstRef = Object.values(prefills).find(Boolean)?.next_ref_no;
  const refs = useMemo(() => {
    if (!firstRef || !picked.length) return '';
    const [d, y, n] = firstRef.split('_');
    const last = `${d}_${y}_${String(Number(n) + picked.length - 1).padStart(4, '0')}`;
    return picked.length === 1 ? firstRef : `${firstRef} … ${last}`;
  }, [firstRef, picked.length]);

  const blocked = picked.some(d => prefills[d.id]?.open_ref_no);
  const textOk = [reasonOther, methodOther, custodian, custodianDept].every(s => LATIN.test(s))
    && picked.every(d => ASSET_KEYS.every(k => {
      const v = ({ ...prefills[d.id]?.asset, ...edits[d.id] })[k] || '';
      return LATIN.test(v) && !tooLong(v);
    }));
  const ready = picked.length > 0 && picked.every(d => prefills[d.id]) && !blocked && textOk
    && (reason || reasonOther.trim()) && (method || methodOther.trim()) && custodian.trim();

  const submit = async () => {
    if (!ready || saving) return;
    if (!window.confirm(tr('dspConfirm').replace('{n}', picked.length).replace('{refs}', refs))) return;
    setSaving(true);
    const done = [];
    try {
      for (const d of picked) {
        const rec = await api('/tools/inventory/disposals', {
          method: 'POST',
          body: JSON.stringify({
            device_id: d.id, dept, date_submitted: todayLocal(), asset: edits[d.id] || {},
            reason, reason_other: reasonOther, method, method_other: methodOther,
            custodian_name: custodian, custodian_department: custodianDept,
          }),
        });
        done.push(rec);
        await download(rec).catch(() => {});
      }
      setToast({ message: tr('dspDone').replace('{refs}', done.map(r => r.ref_no).join(', ')), type: 'success' });
      setPicked([]); setEdits({}); setReason(null); setReasonOther(''); setMethod(null); setMethodOther('');
    } catch (err) {
      setToast({ message: done.length ? `${tr('dspPartly').replace('{refs}', done.map(r => r.ref_no).join(', '))} ${err.message}` : err.message, type: 'error' });
      setPicked(p => p.filter(d => !done.some(r => r.netbox_device_id === d.id)));
    } finally {
      setSaving(false);
      setReloadKey(k => k + 1);
    }
  };

  const section = (title, children) => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <label className="t-eyebrow">{title}</label>
      {children}
    </div>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}
      <FormList reloadKey={reloadKey} onToast={setToast} />

      <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.5 }}>{tr('dspIntro')}</div>

      {section(tr('dspDept'), (
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          {DEPTS.map(d => (
            <button key={d} type="button" onClick={() => setDeptKeep(d)} style={{
              padding: '6px 12px', borderRadius: 'var(--radius-pill)', fontSize: 13, fontFamily: 'inherit', cursor: 'pointer',
              border: `1px solid ${dept === d ? 'var(--accent)' : 'var(--border)'}`,
              background: dept === d ? 'var(--accent-light)' : 'var(--surface)', color: 'var(--text)',
            }}><span style={MONO}>{d}</span> · {tr(`dspDept_${d}`)}</button>
          ))}
          {refs && <span style={{ fontSize: 12, color: 'var(--text-muted)', marginLeft: 6 }}>{tr('dspNumber')}: <span style={MONO}>{refs}</span></span>}
        </div>
      ))}

      <DevicePicker selected={picked} onChange={setPicked} />
      {picked.length > 0 && (
        <div style={{ border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)', overflow: 'hidden', marginTop: -6 }}>
          <div style={{ padding: '7px 11px', fontSize: 11, color: 'var(--text-muted)', background: 'var(--surface-alt)' }}>{tr('dspSection1')}</div>
          {picked.map((d, i) => (
            <div key={d.id} style={{ borderTop: i ? '1px solid var(--border-light)' : 'none' }}>
              <AssetCard device={d} prefill={prefills[d.id]} values={edits[d.id] || {}}
                onChange={(v) => setEdits(e => ({ ...e, [d.id]: v }))} />
            </div>
          ))}
        </div>
      )}

      {section(tr('dspReason'), (
        <Choice name="reason" options={REASONS} value={reason} onChange={setReason}
          other={reasonOther} onOther={setReasonOther} labelOf={o => tr(`dspR_${o}`)} />
      ))}
      {section(tr('dspMethod'), (
        <Choice name="method" options={METHODS} value={method} onChange={setMethod}
          other={methodOther} onOther={setMethodOther} labelOf={o => tr(`dspM_${o}`)} />
      ))}
      {section(tr('dspCustodian'), (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 8 }}>
          <input style={CTL} value={custodian} onChange={e => setCustodian(e.target.value)} placeholder={tr('dspCustodianName')} />
          <input style={CTL} value={custodianDept} onChange={e => setCustodianDept(e.target.value)} placeholder={tr('dspCustodianDept')} />
        </div>
      ))}
      {!textOk && <div style={{ fontSize: 12, color: 'var(--warning)' }}>{tr('dspFixHint')}</div>}

      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <Button variant="primary" icon="fileText" disabled={!ready || saving} onClick={submit}>
          {saving ? '…' : picked.length > 1 ? tr('dspCreateN').replace('{n}', picked.length) : tr('dspCreate')}
        </Button>
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr('dspAfter')}</span>
      </div>
    </div>
  );
}
