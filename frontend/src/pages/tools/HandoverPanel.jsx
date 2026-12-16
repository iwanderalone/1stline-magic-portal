import { useCallback, useEffect, useRef, useState } from 'react';
import { api, apiBlob } from '../../api';
import { Button, Input, Toast } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';
import { ContactPicker, DevicePicker } from '../../components/NetboxPicker';

function todayLocal() {
  const d = new Date();
  const offset = d.getTimezoneOffset();
  return new Date(d.getTime() - offset * 60000).toISOString().slice(0, 10);
}

function emptyLine() {
  return { description: '', quantity: 1, serial_no: '', inventory_no: '', additional_info: '', accessories: '' };
}

/** Handovers waiting for the signed copy; upload replaces the draft in NetBox.
 *  Until then a wrong one can be cancelled (assignments + draft removed from
 *  NetBox) or edited — cancelled, then the form refilled to record it again.
 *  One saved without its employee or signer has no assignment yet: it is
 *  completed in place, and only then can be signed. */
function PendingSignatures({ reloadKey, onToast, onEdit, onComplete, onCancelled }) {
  const { lang, t: tr } = useLang();
  const [items, setItems] = useState([]);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(() => api('/tools/inventory/handovers?status=pending')
    .then(d => setItems(d || [])).catch(() => setItems([])), []);
  useEffect(() => { load(); }, [load, reloadKey]);

  const upload = async (rec, file) => {
    if (!file) return;
    setBusyId(rec.id);
    try {
      const fd = new FormData();
      fd.append('file', file);
      await api(`/tools/inventory/handovers/${rec.id}/signed`, { method: 'POST', body: fd });
      onToast({ message: tr('hoSignedUploaded'), type: 'success' });
      load();
    } catch (err) {
      onToast({ message: err.message, type: 'error' });
    } finally {
      setBusyId(null);
    }
  };

  const cancel = async (rec, edit) => {
    const ask = edit ? 'hoEditConfirm' : 'hoCancelConfirm';
    if (!window.confirm(tr(ask).replace('{name}', rec.employee_name || tr('hoNoEmployee')))) return;
    setBusyId(rec.id);
    try {
      const undone = await api(`/tools/inventory/handovers/${rec.id}`, { method: 'DELETE' });
      onToast({ message: tr(edit ? 'hoEditReady' : 'hoCancelled'), type: 'success' });
      if (edit) onEdit(undone);
      else onCancelled(rec.id);
      load();
    } catch (err) {
      onToast({ message: err.message, type: 'error' });
    } finally {
      setBusyId(null);
    }
  };

  if (!items.length) return null;
  return (
    <div style={{
      border: '1px solid var(--border)', borderLeft: '3px solid var(--warning)', borderRadius: 'var(--radius-sm)',
      background: 'var(--surface)', display: 'flex', flexDirection: 'column',
    }}>
      <div style={{ padding: '10px 14px', fontSize: 13, fontWeight: 600 }}>
        {tr('hoPendingTitle').replace('{n}', items.length)}
      </div>
      {items.map(rec => { const incomplete = !rec.assignment_ids?.length; return (
        <div key={rec.id} style={{
          display: 'grid', gridTemplateColumns: 'minmax(0,1fr) auto', gap: 10, alignItems: 'center',
          padding: '9px 14px', borderTop: '1px solid var(--border-light)',
        }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>
              {rec.employee_name || tr('hoNoEmployee')}
              <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 400 }}>
                {' '}· {new Date(rec.handover_date).toLocaleDateString(lang === 'ru' ? 'ru-RU' : 'en-GB')}
              </span>
              {incomplete && <span style={{ fontSize: 11, color: 'var(--warning)', fontWeight: 400 }}> · {tr('hoIncomplete')}</span>}
            </div>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {rec.devices.map(d => [d.asset_tag, d.label].filter(Boolean).join(' ')).join(' · ')}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            {rec.draft_url && (
              <a href={rec.draft_url} target="_blank" rel="noreferrer" className="btn btn-ghost btn-sm">{tr('hoDraft')} ↗</a>
            )}
            {!incomplete && <Button variant="ghost" size="sm" disabled={busyId === rec.id} onClick={() => cancel(rec, true)}>{tr('hoEdit')}</Button>}
            <Button variant="ghost" size="sm" disabled={busyId === rec.id} onClick={() => cancel(rec, false)}>{tr('hoCancel')}</Button>
            {incomplete ? (
              <Button variant="secondary" size="sm" disabled={busyId === rec.id} onClick={() => onComplete(rec)}>{tr('hoComplete')}</Button>
            ) : <label className="btn btn-secondary btn-sm" style={{ cursor: busyId === rec.id ? 'wait' : 'pointer' }}>
              <Icon name="paperclip" size={13} /> {busyId === rec.id ? '…' : tr('hoUploadSigned')}
              <input type="file" accept=".pdf,.png,.jpg,.jpeg" style={{ display: 'none' }} disabled={busyId === rec.id}
                onChange={e => { upload(rec, e.target.files?.[0]); e.target.value = ''; }} />
            </label>}
          </div>
        </div>
      ); })}
    </div>
  );
}

/** The Handover tab of Inventory (its header and tabs come from InventoryPanel). */
export default function HandoverPanel({ subPath }) {
  const { t: tr } = useLang();
  // Two ways to produce a handover: from the inventory, which also records the
  // assignment in NetBox, or free-text, which still works with no NetBox at all.
  const [mode, setMode] = useState('netbox');   // netbox | manual
  const [employee, setEmployee] = useState(null);
  const [signedBy, setSignedBy] = useState(null);
  const [picked, setPicked] = useState([]);
  const [result, setResult] = useState(null);
  const [employeeName, setEmployeeName] = useState('');
  const [position, setPosition] = useState('');
  const [period, setPeriod] = useState('');
  const [purpose, setPurpose] = useState('');
  const [date, setDate] = useState(todayLocal());
  const [devices, setDevices] = useState([emptyLine()]);
  const [comments, setComments] = useState('');
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState(null);
  const [pendingKey, setPendingKey] = useState(0);
  const [completing, setCompleting] = useState(null);   // id of the incomplete handover being filled in
  const formRef = useRef(null);

  // A cancelled or incomplete handover comes as ids; refill the form with the same people and devices.
  const refill = async (undone, recordId = null) => {
    setMode('netbox');
    setResult(null);
    setCompleting(recordId);
    if (undone.handover_date) setDate(undone.handover_date);
    if (undone.form) {
      setPosition(undone.form.position || '');
      setPeriod(undone.form.assignment_period || '');
      setPurpose(undone.form.purpose || '');
      setComments(undone.form.comments || '');
    }
    const contact = (id) => (id ? api(`/tools/inventory/contacts/${id}`).catch(() => null) : null);
    const [emp, sig, ...devs] = await Promise.all([
      contact(undone.employee_contact_id), contact(undone.signed_by_contact_id),
      ...undone.device_ids.map(id => api(`/tools/inventory/devices/${id}`).catch(() => null)),
    ]);
    setEmployee(emp);
    setSignedBy(sig);
    setPicked(devs.filter(Boolean));
    formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  const complete = (rec) => refill({
    employee_contact_id: rec.employee_contact_id,
    signed_by_contact_id: rec.form?.signed_by_contact_id,
    device_ids: rec.devices.map(d => d.id),
    handover_date: rec.handover_date,
    form: rec.form,
  }, rec.id);

  const stopCompleting = () => {
    setCompleting(null);
    setEmployee(null); setSignedBy(null); setPicked([]);
    setPosition(''); setPeriod(''); setPurpose(''); setComments('');
    setDate(todayLocal());
  };

  // 'devices/12,13' (under #inventory/handover/) — arriving from Intake with the new devices picked.
  useEffect(() => {
    const m = /^devices\/([\d,]+)$/.exec(subPath || '');
    if (!m) return;
    const ids = m[1].split(',').filter(Boolean).slice(0, 50);
    setMode('netbox');
    Promise.all(ids.map(id => api(`/tools/inventory/devices/${id}`).catch(() => null)))
      .then(devs => setPicked(devs.filter(Boolean)));
  }, [subPath]);

  const setLine = (i, key) => (e) => {
    const v = key === 'quantity' ? Math.max(1, Number(e.target.value) || 1) : e.target.value;
    setDevices(ds => ds.map((d, idx) => (idx === i ? { ...d, [key]: v } : d)));
  };
  const addLine = () => setDevices(ds => (ds.length >= 50 ? ds : [...ds, emptyLine()]));
  const removeLine = (i) => setDevices(ds => (ds.length <= 1 ? ds : ds.filter((_, idx) => idx !== i)));

  // Only the devices and the date are needed; who and why can be filled in later.
  const canSubmit = mode === 'netbox'
    ? !!(picked.length && date)
    : !!date && devices.every(d => d.description.trim());
  const willAssign = !!(employee && signedBy);   // NetBox needs both to record who holds it

  const recordInNetbox = async (e) => {
    e.preventDefault();
    if (busy || !canSubmit) return;
    setBusy(true);
    setResult(null);
    try {
      const res = await api('/tools/inventory/handover/record', {
        method: 'POST',
        body: JSON.stringify({
          record_id: completing,
          employee_contact_id: employee?.id ?? null,
          signed_by_contact_id: signedBy?.id ?? null,
          device_ids: picked.map(d => d.id),
          position: position.trim(),
          date,
          assignment_period: period.trim() || null,
          purpose: purpose.trim() || null,
          comments: comments.trim() || null,
        }),
      });
      setResult(res);
      setToast({ message: tr(willAssign ? 'hoRecorded' : 'hoSavedIncomplete'), type: 'success' });
      if (completing) stopCompleting();
      else setPicked([]);
      setPendingKey(k => k + 1);
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const submit = async (e) => {
    e.preventDefault();
    if (busy || !canSubmit) return;
    setBusy(true);
    try {
      const payload = {
        employee_name: employeeName.trim(),
        position: position.trim(),
        assignment_period: period.trim() || null,
        purpose: purpose.trim() || null,
        date,
        devices: devices.map(d => ({
          description: d.description.trim(),
          quantity: d.quantity,
          serial_no: d.serial_no.trim() || null,
          inventory_no: d.inventory_no.trim() || null,
          additional_info: d.additional_info.trim() || null,
          accessories: d.accessories.trim() || null,
        })),
        comments: comments.trim() || null,
      };
      const blob = await apiBlob('/tools/inventory/handover', { method: 'POST', body: JSON.stringify(payload) });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${['handover', employeeName.trim().replace(/\s+/g, '_'), date].filter(Boolean).join('-')}.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setToast({ message: tr('handoverGenerated'), type: 'success' });
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const inputStyle = {
    padding: '8px 11px', border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)',
    fontSize: 13, background: 'var(--surface-alt)', color: 'var(--text)', outline: 'none', width: '100%',
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}

      <PendingSignatures reloadKey={pendingKey} onToast={setToast} onEdit={undone => refill(undone)}
        onComplete={complete} onCancelled={id => { if (id === completing) stopCompleting(); }} />

      <div style={{ display: 'flex', gap: 6 }}>
        {[['netbox', tr('hoModeNetbox')], ['manual', tr('hoModeManual')]].map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => { setMode(id); setResult(null); }}
            style={{
              padding: '5px 14px', fontSize: 12, fontWeight: 600, cursor: 'pointer',
              borderRadius: 'var(--radius-sm)', fontFamily: 'inherit',
              border: `1px solid ${mode === id ? 'var(--accent)' : 'var(--border)'}`,
              background: mode === id ? 'var(--accent)' : 'transparent',
              color: mode === id ? 'var(--accent-on)' : 'var(--text-muted)',
            }}
          >{label}</button>
        ))}
      </div>

      {result && (
        <div style={{
          border: '1px solid var(--border)', borderLeft: '3px solid var(--success)',
          borderRadius: 'var(--radius-sm)', padding: '12px 14px', display: 'flex',
          flexDirection: 'column', gap: 6, background: 'var(--surface)',
        }}>
          <div style={{ fontSize: 13, fontWeight: 600 }}>
            {result.assignments.length ? tr('hoRecordedTitle').replace('{n}', result.assignments.length) : tr('hoSavedIncomplete')}
          </div>
          {result.attachment_url && (
            <a href={result.attachment_url} target="_blank" rel="noreferrer"
               style={{ fontSize: 13, color: 'var(--accent)', textDecoration: 'none' }}>
              {tr('hoDownloadDoc')} ↗
            </a>
          )}
          <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{tr(result.assignments.length ? 'hoSignNext' : 'hoCompleteNext')}</div>
          {result.skipped?.length > 0 && (
            <div style={{ fontSize: 12, color: 'var(--danger)' }}>
              {tr('hoSkipped')}: {result.skipped.join('; ')}
            </div>
          )}
        </div>
      )}

      <form ref={formRef} onSubmit={mode === 'netbox' ? recordInNetbox : submit} style={{
        display: 'flex', flexDirection: 'column', gap: 14, padding: 18,
        border: '1px solid var(--border)', borderRadius: 'var(--radius)', background: 'var(--surface-alt)',
      }}>
        {mode === 'netbox' && completing && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13, fontWeight: 600 }}>
            <span style={{ flex: 1 }}>{tr('hoCompleting')}</span>
            <Button type="button" variant="ghost" size="sm" onClick={stopCompleting}>{tr('hoStopCompleting')}</Button>
          </div>
        )}
        {mode === 'netbox' && (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <ContactPicker label={tr('hoEmployee')} value={employee} onChange={setEmployee} hint={tr('hoEmployeeHint')} />
            <ContactPicker label={tr('hoSignedBy')} value={signedBy} onChange={setSignedBy} hint={tr('hoSignedByHint')} />
          </div>
        )}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          {mode === 'manual' && (
            <Input label={tr('handoverEmployee')} value={employeeName} onChange={e => setEmployeeName(e.target.value)} maxLength={200} />
          )}
          <Input label={tr('handoverPosition')} value={position} onChange={e => setPosition(e.target.value)} maxLength={200} />
          <Input label={tr('handoverPeriod')} value={period} onChange={e => setPeriod(e.target.value)} maxLength={200} placeholder={tr('handoverPeriodPlaceholder')} />
          <Input label={tr('handoverDate')} type="date" value={date} onChange={e => setDate(e.target.value)} required />
        </div>
        <Input label={tr('handoverPurpose')} value={purpose} onChange={e => setPurpose(e.target.value)} maxLength={500} />

        {mode === 'netbox' && <DevicePicker selected={picked} onChange={setPicked} />}

        {mode === 'manual' && <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <label className="t-eyebrow">{tr('handoverDevices')}</label>
            <span style={{ flex: 1 }} />
            <Button type="button" variant="ghost" size="sm" icon="plus" onClick={addLine} disabled={devices.length >= 50}>
              {tr('handoverAddDevice')}
            </Button>
          </div>
          {devices.map((d, i) => (
            <div key={i} style={{
              display: 'flex', flexDirection: 'column', gap: 8, padding: 10,
              border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)',
            }}>
              <div style={{ display: 'grid', gridTemplateColumns: '2.4fr 0.7fr auto', gap: 8, alignItems: 'center' }}>
                <input style={inputStyle} placeholder={tr('handoverDescription')} value={d.description} onChange={setLine(i, 'description')} required />
                <input style={inputStyle} type="number" min={1} max={999} placeholder={tr('handoverQty')} value={d.quantity} onChange={setLine(i, 'quantity')} />
                <button
                  type="button" onClick={() => removeLine(i)} disabled={devices.length <= 1}
                  title={tr('handoverRemoveDevice')}
                  style={{
                    background: 'none', border: 'none', cursor: devices.length <= 1 ? 'default' : 'pointer',
                    opacity: devices.length <= 1 ? 0.3 : 1, color: 'var(--danger)', padding: 4,
                  }}
                >
                  <Icon name="x" size={16} />
                </button>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 8 }}>
                <input style={inputStyle} placeholder={tr('handoverSerial')} value={d.serial_no} onChange={setLine(i, 'serial_no')} />
                <input style={inputStyle} placeholder={tr('handoverInvNo')} value={d.inventory_no} onChange={setLine(i, 'inventory_no')} />
                <input style={inputStyle} placeholder={tr('handoverAdditionalInfo')} value={d.additional_info} onChange={setLine(i, 'additional_info')} />
                <input style={inputStyle} placeholder={tr('handoverAccessories')} value={d.accessories} onChange={setLine(i, 'accessories')} />
              </div>
            </div>
          ))}
        </div>}

        <Input label={tr('handoverComments')} value={comments} onChange={e => setComments(e.target.value)} maxLength={1000} />

        {mode === 'netbox' && !willAssign && (
          <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{tr('hoIncompleteHint')}</div>
        )}
        <div>
          <Button type="submit" variant="primary" disabled={busy || !canSubmit} icon="fileText">
            {mode === 'netbox' ? tr(willAssign ? 'hoGenerateRecord' : 'hoSaveIncomplete') : tr('handoverGenerate')}
          </Button>
        </div>
      </form>
    </div>
  );
}
