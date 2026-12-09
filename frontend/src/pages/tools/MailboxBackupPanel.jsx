import { useState, useEffect, useCallback, useRef } from 'react';
import { api } from '../../api';
import { Button, Badge, Toast, EmptyState, PageHeader, Tabs } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';

const RUNNING = ['queued', 'running'];
// Yandex 360 organisation of a job (the server decides it by the address's domain).
const ORG_BADGE = { viory: { color: 'blue', label: 'Viory' }, ruptly: { color: 'green', label: 'Ruptly' } };

function human(n) {
  if (n == null) return '—';
  let v = Number(n);
  for (const u of ['B', 'KiB', 'MiB', 'GiB']) {
    if (v < 1024) return `${v.toFixed(1)} ${u}`;
    v /= 1024;
  }
  return `${v.toFixed(1)} TiB`;
}

function duration(a, b) {
  if (!a || !b) return '—';
  const sec = Math.max(0, Math.round((new Date(b) - new Date(a)) / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  return `${m}m ${sec % 60}s`;
}

function formatEta(sec) {
  if (sec < 60) return '< 1m';
  const h = Math.floor(sec / 3600);
  const m = Math.round((sec % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

// ETA from the rate over the last couple of minutes of the current phase.
// The job's own start time won't do: a large Disk spends its first ~20 minutes
// listing folders with nothing downloaded, so an average since the start reads
// "260h" for a job that is really pulling 60 MB/s. Samples are kept per job
// across polls; a phase change (or the counter going back) starts over.
const ETA_WINDOW_MS = 120_000;
function useEta(phase, done, total, minDone) {
  const samples = useRef({ phase: null, list: [] });
  const now = Date.now();
  const s = samples.current;
  if (s.phase !== phase || (s.list.length && done < s.list[s.list.length - 1].done)) {
    samples.current = { phase, list: [] };
  }
  const list = samples.current.list;
  if (done != null && (!list.length || list[list.length - 1].done !== done || now - list[list.length - 1].t > 5000)) {
    list.push({ t: now, done });
  }
  while (list.length > 2 && now - list[1].t > ETA_WINDOW_MS) list.shift();
  if (!total || !done || done < minDone || list.length < 2) return null;
  const first = list[0], last = list[list.length - 1];
  const elapsedSec = (last.t - first.t) / 1000;
  if (elapsedSec < 10) return null;
  const rate = (last.done - first.done) / elapsedSec;
  const remaining = total - done;
  if (rate <= 0 || remaining <= 0) return null;
  return formatEta(remaining / rate);
}

const STATUS_COLOR = { failed: 'red', running: 'gray', queued: 'gray', canceled: 'gray' };

// "8 Oct 2026, 01:59" — no seconds.
const fmtJobTime = (iso) => {
  const d = new Date(iso);
  return `${d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}, ${d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;
};
const BYTE_PHASES = ['downloading', 'archiving', 'hashing', 'uploading'];

function ProgressBar({ job, tr }) {
  const phaseKey = {
    connecting: 'toolPhConnecting', listing: 'toolPhListing', fetching: 'toolPhFetching', downloading: 'toolPhDownloading',
    reconnecting: 'toolPhReconnecting',
    archiving: 'toolPhArchiving', hashing: 'toolPhHashing', uploading: 'toolPhUploading',
    verifying: 'toolPhVerifying', mbox: 'toolPhMbox', queued: 'toolPhQueued',
  }[job.phase] || null;
  // fetching tracks messages; archiving/hashing/uploading track bytes; other
  // phases (listing, verifying, mbox) show an indeterminate sweep.
  const isMsgPhase = job.phase === 'fetching' && job.messages_total > 0;
  const isBytePhase = BYTE_PHASES.includes(job.phase) && job.bytes_total > 0;
  const determinate = isMsgPhase || isBytePhase;
  const done = isMsgPhase ? job.messages_done : job.bytes_done;
  const total = isMsgPhase ? job.messages_total : job.bytes_total;
  const pct = determinate ? Math.min(100, Math.round((done / total) * 100)) : null;
  const etaText = useEta(job.phase, determinate ? done : null, total, isMsgPhase ? 20 : 1);
  const eta = determinate ? etaText : null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: 'var(--text-secondary)' }}>
        <span>
          {phaseKey ? tr(phaseKey) : job.phase}
          {job.current_folder ? ` — ${job.current_folder}` : ''}
        </span>
        <span style={{ fontFamily: 'var(--font-mono)' }}>
          {determinate
            ? `${isMsgPhase ? done : human(done)}/${isMsgPhase ? total : human(total)} · ${pct}%${eta ? ` · ${tr('toolEtaLbl')} ${eta}` : ''}`
            : (job.messages_total ? `${job.messages_total} ${job.kind === 'disk' ? tr('toolFiles').toLowerCase() : 'msg'}` : '')}
        </span>
      </div>
      <div style={{ height: 8, background: 'var(--surface-sunken)', borderRadius: 4, overflow: 'hidden', position: 'relative' }}>
        {determinate ? (
          <div style={{ width: `${pct}%`, height: '100%', background: 'var(--accent)', borderRadius: 4, transition: 'width 0.5s' }} />
        ) : (
          <div className="tool-indeterminate" style={{
            position: 'absolute', width: '35%', height: '100%',
            background: 'var(--accent)', borderRadius: 4, opacity: 0.7,
            animation: 'toolSweep 1.4s ease-in-out infinite',
          }} />
        )}
      </div>
      <style>{`@keyframes toolSweep { 0% { left: -35%; } 100% { left: 100%; } }`}</style>
    </div>
  );
}

// What happens / happened to the employee's Yandex 360 account around the backup.
function AccountLine({ job, tr }) {
  const r = job.account_result;
  let text, color = 'var(--text-muted)';
  if (r === 'blocked') text = tr('toolAccBlocked');
  else if (r && r.startsWith('block failed')) { text = `${tr('toolAccBlockFailed')}: ${r.replace(/^block failed:\s*/, '')}`; color = 'var(--danger)'; }
  else if (r) { text = tr('toolAccLeftActive'); color = 'var(--warning)'; }
  else if (RUNNING.includes(job.status) && job.account_action === 'restore') text = tr('toolAccWillRestore');
  else if (RUNNING.includes(job.status) && job.account_action === 'block') text = tr('toolAccWillBlock');
  if (!text) return null;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color }}>
      <Icon name="shield" size={12} color={color} />
      <span>{text}</span>
    </div>
  );
}

function JobRow({ job, tr, onCancel, cancelling, showOrg }) {
  const [open, setOpen] = useState(false);
  const active = RUNNING.includes(job.status);
  return (
    <div style={{ border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)', padding: '10px 14px', background: 'var(--surface-alt)', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer' }} onClick={() => setOpen(o => !o)}>
        {/* Success is the quiet default: a muted check, no pill. */}
        {job.status === 'success'
          ? <Icon name="check" size={13} color="var(--text-muted)" />
          : <Badge color={STATUS_COLOR[job.status] || 'gray'}>{tr(`toolSt_${job.status}`) || job.status}</Badge>}
        <span style={{ fontWeight: 600, fontSize: 13 }}>{job.email}</span>
        {showOrg && ORG_BADGE[job.org] && <Badge color={ORG_BADGE[job.org].color}>{ORG_BADGE[job.org].label}</Badge>}
        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr(job.kind === 'disk' ? 'toolKindDisk' : 'toolKindMail')}</span>
        <span style={{ flex: 1 }} />
        {active && (
          <Button
            variant="danger" size="sm" disabled={cancelling}
            onClick={(e) => { e.stopPropagation(); onCancel(job); }}
          >
            {tr('toolCancel')}
          </Button>
        )}
        <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
          {job.requested_by} · {fmtJobTime(job.created_at)}
        </span>
        <span style={{ display: 'flex', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s' }}>
          <Icon name="chevronDown" size={13} />
        </span>
      </div>
      {active && <ProgressBar job={job} tr={tr} />}
      <AccountLine job={job} tr={tr} />
      {job.status === 'failed' && (
        <div style={{ fontSize: 12, color: 'var(--danger)', whiteSpace: 'pre-wrap' }}>{job.error}</div>
      )}
      {open && (
        <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '4px 14px', fontSize: 12, color: 'var(--text-secondary)' }}>
          {job.kind === 'disk' ? <>
            <span className="t-eyebrow">{tr('toolFiles')}</span>
            <span>{job.messages_done ?? '—'}{job.messages_total ? ` / ${job.messages_total}` : ''}</span>
            {job.skipped > 0 && <>
              <span className="t-eyebrow">{tr('toolSkipped')}</span>
              <span style={{ color: 'var(--warning)' }} title={tr('toolSkippedHint')}>{job.skipped} — {tr('toolSkippedHint')}</span>
            </>}
          </> : <>
            <span className="t-eyebrow">{tr('toolMessages')}</span>
            <span>{job.messages_done ?? '—'}{job.messages_total ? ` / ${job.messages_total}` : ''} ({job.folders_total ?? '—'} {tr('toolFolders')})</span>
          </>}
          <span className="t-eyebrow">{tr('toolArchive')}</span>
          <span>{human(job.archive_size)}{job.mbox_count ? ` · ${job.mbox_count} mbox` : ''}</span>
          <span className="t-eyebrow">SHA-256</span>
          <span style={{ fontFamily: 'var(--font-mono)', wordBreak: 'break-all' }}>{job.sha256 || '—'}</span>
          <span className="t-eyebrow">S3</span>
          <span style={{ fontFamily: 'var(--font-mono)', wordBreak: 'break-all' }}>{job.s3_url || '—'}</span>
          <span className="t-eyebrow">{tr('toolDuration')}</span>
          <span>{duration(job.started_at, job.finished_at)}</span>
        </div>
      )}
    </div>
  );
}

// ── Address hints ──────────────────────────────────────────────────────────
// Type a name and the domains drop down under it (as on exchange sign-up
// forms): click, Enter or Tab completes it to name@domain. Arrows move.
const TOKEN_SEP = /[\s,;]/;

function tokenAt(text, caret) {
  let a = caret;
  while (a > 0 && !TOKEN_SEP.test(text[a - 1])) a -= 1;
  let b = caret;
  while (b < text.length && !TOKEN_SEP.test(text[b])) b += 1;
  return { a, b, tok: text.slice(a, b) };
}

function addressHints(text, caret, domains) {
  if (!domains.length || caret == null) return null;
  const { a, b, tok } = tokenAt(text, caret);
  if (!tok || caret !== b) return null;                        // only while typing at the end of a word
  const lineStart = text.lastIndexOf('\n', a - 1) + 1;
  if (text.slice(lineStart, a).includes('#')) return null;      // inside a comment
  const at = tok.indexOf('@');
  const local = at < 0 ? tok : tok.slice(0, at);
  const part = at < 0 ? '' : tok.slice(at + 1).toLowerCase();
  if (!local || /[@:#]/.test(local)) return null;
  const items = domains
    .filter(d => d.domain.startsWith(part) && d.domain !== part)
    .map(d => ({ ...d, local, address: `${local}@${d.domain}` }));
  return items.length ? { a, b, items } : null;
}

// Pixel position of a character inside a textarea, via an off-screen copy
// with the same box and font.
function caretCoords(el, index) {
  const cs = window.getComputedStyle(el);
  const div = document.createElement('div');
  for (const p of ['boxSizing', 'width', 'padding', 'border', 'fontFamily', 'fontSize', 'fontWeight',
    'lineHeight', 'letterSpacing', 'wordSpacing', 'tabSize']) div.style[p] = cs[p];
  Object.assign(div.style, { position: 'absolute', visibility: 'hidden', whiteSpace: 'pre-wrap', wordWrap: 'break-word', top: '0', left: '-9999px' });
  div.textContent = el.value.slice(0, index);
  const mark = document.createElement('span');
  mark.textContent = '​';
  div.appendChild(mark);
  document.body.appendChild(div);
  const out = { top: mark.offsetTop - el.scrollTop, left: mark.offsetLeft - el.scrollLeft, line: parseFloat(cs.lineHeight) || 20 };
  document.body.removeChild(div);
  return out;
}

function AddressBatchInput({ value, onChange, domains, placeholder, style }) {
  const ref = useRef(null);
  const [caret, setCaret] = useState(null);
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState(false);   // Esc hides until the text changes
  const [active, setActive] = useState(0);
  const hints = focused && !dismissed ? addressHints(value, caret, domains) : null;
  const pos = hints && ref.current ? caretCoords(ref.current, hints.a) : null;

  useEffect(() => { setActive(0); }, [hints?.a, hints?.items.length]);

  const syncCaret = () => setCaret(ref.current?.selectionStart ?? null);

  const accept = (item) => {
    const atEnd = hints.b >= value.length;
    const insert = item.address + (atEnd ? '\n' : '');
    const next = value.slice(0, hints.a) + insert + value.slice(hints.b);
    const at = hints.a + insert.length;
    onChange(next);
    setCaret(at);
    requestAnimationFrame(() => { ref.current?.focus(); ref.current?.setSelectionRange(at, at); });
  };

  const onKeyDown = (e) => {
    if (!hints) return;
    const n = hints.items.length;
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(i => (i + 1) % n); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(i => (i - 1 + n) % n); }
    else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); accept(hints.items[Math.min(active, n - 1)]); }
    else if (e.key === 'Escape') { e.preventDefault(); setDismissed(true); }
  };

  return (
    <div style={{ position: 'relative' }}>
      <textarea
        ref={ref}
        value={value}
        onChange={e => { onChange(e.target.value); setCaret(e.target.selectionStart); setDismissed(false); }}
        onKeyDown={onKeyDown}
        onKeyUp={e => { if (!['ArrowDown', 'ArrowUp', 'Enter', 'Tab', 'Escape'].includes(e.key) || !hints) syncCaret(); }}
        onClick={syncCaret}
        onScroll={syncCaret}
        onFocus={() => { setFocused(true); syncCaret(); }}
        onBlur={() => setFocused(false)}
        rows={4}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        style={{ ...style, width: '100%', boxSizing: 'border-box' }}
      />
      {hints && pos && (
        <div role="listbox" style={{
          position: 'absolute', zIndex: 950,
          top: pos.top + pos.line + 4,
          left: Math.max(0, Math.min(pos.left - 8, (ref.current?.clientWidth || 400) - 280)),
          minWidth: 260, padding: 4,
          background: 'var(--surface-elevated)', border: '1px solid var(--border)',
          borderRadius: 'var(--radius)', boxShadow: 'var(--shadow-lg)',
          animation: 'fadeUp 160ms var(--ease-entry)',
        }}>
          {hints.items.map((it, i) => (
            <button
              key={it.domain} type="button" role="option" aria-selected={i === active}
              onMouseDown={e => { e.preventDefault(); accept(it); }}
              onMouseEnter={() => setActive(i)}
              style={{
                display: 'flex', alignItems: 'center', gap: 10, width: '100%',
                padding: '7px 10px', border: 'none', borderRadius: 'var(--radius-sm)',
                background: i === active ? 'var(--surface-alt)' : 'transparent',
                color: 'var(--text)', fontSize: 13, fontFamily: 'var(--font-mono)',
                textAlign: 'left', cursor: 'pointer',
              }}
            >
              <span style={{ flex: 1, whiteSpace: 'nowrap' }}>
                <span style={{ fontWeight: 600 }}>{it.local}</span>
                <span style={{ color: 'var(--text-secondary)' }}>@{it.domain}</span>
              </span>
              {ORG_BADGE[it.org] && <Badge color={ORG_BADGE[it.org].color}>{ORG_BADGE[it.org].label}</Badge>}
            </button>
          ))}
          <div style={{ padding: '4px 10px 2px', fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-sans)' }}>
            ↑↓ · Enter / Tab · Esc
          </div>
        </div>
      )}
    </div>
  );
}

function parseBatch(text) {
  // Full addresses only, one per line (commas and spaces work too). '#' starts a comment.
  // A bare login is refused: the same login can exist in Viory and Ruptly.
  const logins = [];
  const errors = [];
  text.split('\n').forEach((raw, i) => {
    raw.split('#')[0].split(/[\s,;]+/).filter(Boolean).forEach(tok => {
      if (/^[^\s@:]+@[^\s@:]+\.[^\s@:]+$/.test(tok)) logins.push(tok);
      else errors.push(i + 1);
    });
  });
  return { logins: [...new Set(logins)], errors: [...new Set(errors)] };
}

export default function MailboxBackupPanel() {
  const { t: tr } = useLang();
  const [enabled, setEnabled] = useState(null);   // null = loading
  const [doMail, setDoMail] = useState(true);
  const [doDisk, setDoDisk] = useState(false);
  const [blockAfter, setBlockAfter] = useState(() => {
    try { return localStorage.getItem('mbBlockAfter') !== '0'; } catch { return true; }
  });
  const toggleBlock = (on) => {
    setBlockAfter(on);
    try { localStorage.setItem('mbBlockAfter', on ? '1' : '0'); } catch { /* per-browser nicety only */ }
  };
  const [batchText, setBatchText] = useState('');
  const [jobs, setJobs] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const PAGE_SIZE = 10;
  const [failedCount, setFailedCount] = useState(0);
  const [showFailed, setShowFailed] = useState(() => {
    try { return localStorage.getItem('mbShowFailed') !== '0'; } catch { return true; }
  });
  const [ruptly, setRuptly] = useState(false);   // second org configured → filter + badges
  const [domains, setDomains] = useState([]);     // [{domain, org}] offered as address hints
  const [org, setOrg] = useState(() => {
    try { return localStorage.getItem('mbOrg') || 'all'; } catch { return 'all'; }
  });
  const pickOrg = (o) => {
    setOrg(o);
    setPage(1);
    try { localStorage.setItem('mbOrg', o); } catch { /* per-browser nicety only */ }
  };
  const [busy, setBusy] = useState(false);
  const [cancellingId, setCancellingId] = useState(null);
  const [toast, setToast] = useState(null);
  const pollRef = useRef(null);

  useEffect(() => {
    api('/tools/status').then(d => { setEnabled(!!d?.mailbox_backup); setRuptly(!!d?.backup_ruptly); setDomains(d?.backup_domains || []); }).catch(() => setEnabled(false));
  }, []);

  const loadJobs = useCallback(async () => {
    try {
      const orgQ = ruptly && org !== 'all' ? `&org=${org}` : '';
      const d = await api(`/tools/mailbox-backup/jobs?page=${page}&page_size=${PAGE_SIZE}&show_failed=${showFailed}${orgQ}`);
      setJobs(d.items);
      setTotal(d.total);
      setFailedCount(d.failed ?? 0);
    } catch { /* keep last */ }
  }, [page, showFailed, ruptly, org]);

  const toggleFailed = (on) => {
    setShowFailed(on);
    setPage(1);
    try { localStorage.setItem('mbShowFailed', on ? '1' : '0'); } catch { /* per-browser nicety only */ }
  };

  useEffect(() => { loadJobs(); }, [loadJobs]);

  // Poll fast while any job is active, slow otherwise
  useEffect(() => {
    const anyActive = jobs.some(j => RUNNING.includes(j.status));
    clearInterval(pollRef.current);
    pollRef.current = setInterval(loadJobs, anyActive ? 2000 : 30000);
    return () => clearInterval(pollRef.current);
  }, [jobs, loadJobs]);

  const parsed = parseBatch(batchText);
  const canSubmit = parsed.logins.length > 0 && parsed.errors.length === 0 && (doMail || doDisk);

  const start = async (e) => {
    e.preventDefault();
    if (busy || !canSubmit) return;
    setBusy(true);
    try {
      await api('/tools/mailbox-backup', {
        method: 'POST',
        body: JSON.stringify({ logins: parsed.logins, mail: doMail, disk: doDisk, block_after: blockAfter }),
      });
      setBatchText('');
      setToast({ message: tr('toolStarted'), type: 'success' });
      if (page !== 1) setPage(1); else await loadJobs();
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const cancelJob = async (job) => {
    if (cancellingId) return;
    if (!window.confirm(tr('toolCancelConfirm').replace('{email}', job.email))) return;
    setCancellingId(job.id);
    try {
      await api(`/tools/mailbox-backup/jobs/${job.id}/cancel`, { method: 'POST' });
      setToast({ message: tr('toolCanceled'), type: 'success' });
      await loadJobs();
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    } finally {
      setCancellingId(null);
    }
  };

  const inputStyle = {
    padding: '9px 12px', fontSize: 13, fontFamily: 'inherit',
    background: 'var(--surface)', border: '1px solid var(--border)',
    borderRadius: 'var(--radius-sm)', color: 'var(--text)', outline: 'none',
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}

      <PageHeader title={tr('toolMailboxBackup')} subtitle={tr('toolMbSubtitle')} />

      {enabled === false && (
        <EmptyState icon={<Icon name="archive" size={40} />} title={tr('toolNotConfigured')} subtitle={tr('toolNotConfiguredDesc')} />
      )}

      {enabled && (
        <>
          <form onSubmit={start} style={{
            display: 'flex', flexDirection: 'column', gap: 12, padding: 18,
            border: '1px solid var(--border)', borderRadius: 'var(--radius)', background: 'var(--surface-alt)',
          }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <label className="t-eyebrow">{tr('toolBatchLbl')}</label>
              <AddressBatchInput
                value={batchText}
                onChange={setBatchText}
                domains={domains}
                placeholder={tr('toolBatchPlaceholder')}
                style={{ ...inputStyle, fontFamily: 'var(--font-mono)', resize: 'vertical', lineHeight: 1.6 }}
              />
              <div style={{ fontSize: 12, color: parsed.errors.length ? 'var(--danger)' : 'var(--text-muted)' }}>
                {parsed.errors.length
                  ? `${tr('toolBatchBadLines')}: ${parsed.errors.join(', ')}`
                  : (parsed.logins.length > 0 ? `${parsed.logins.length} ${tr('toolBatchParsed')}` : tr('toolBatchEmpty'))}
              </div>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 16, fontSize: 13, color: 'var(--text-secondary)' }}>
              <span className="t-eyebrow" style={{ marginBottom: 0 }}>{tr('toolWhat')}</span>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={doMail} onChange={e => setDoMail(e.target.checked)} />
                {tr('toolKindMail')}
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={doDisk} onChange={e => setDoDisk(e.target.checked)} />
                {tr('toolKindDisk')}
              </label>
            </div>

            <label style={{ display: 'flex', alignItems: 'flex-start', gap: 6, cursor: 'pointer', fontSize: 13, color: 'var(--text-secondary)' }}>
              <input type="checkbox" checked={blockAfter} onChange={e => toggleBlock(e.target.checked)} style={{ marginTop: 3 }} />
              <span>
                {tr('toolBlockAfter')}
                <span style={{ display: 'block', fontSize: 12, color: 'var(--text-muted)' }}>{tr('toolBlockAfterHint')}</span>
              </span>
            </label>

            <div>
              <Button type="submit" variant="primary" disabled={busy || !canSubmit} icon="archive">
                {(() => {
                  const n = parsed.logins.length * ((doMail ? 1 : 0) + (doDisk ? 1 : 0));
                  return n > 1 ? `${tr('toolStartBackup')} (${n})` : tr('toolStartBackup');
                })()}
              </Button>
            </div>
          </form>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div className="t-eyebrow">{tr('toolJobs')} ({total})</div>
                {ruptly && (
                  <Tabs
                    tabs={[{ id: 'all', label: tr('toolOrgAll') }, { id: 'viory', label: 'Viory' }, { id: 'ruptly', label: 'Ruptly' }]}
                    active={org}
                    onChange={pickOrg}
                  />
                )}
              </div>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: 'var(--text-secondary)', cursor: 'pointer' }}>
                <input type="checkbox" checked={showFailed} onChange={e => toggleFailed(e.target.checked)} />
                {tr('toolShowFailed')}{failedCount > 0 && ` (${failedCount})`}
              </label>
            </div>
            {jobs.length === 0
              ? <div style={{ fontSize: 13, color: 'var(--text-muted)' }}>{tr('toolNoJobs')}</div>
              : jobs.map(j => (
                  <JobRow key={j.id} job={j} tr={tr} onCancel={cancelJob} cancelling={cancellingId === j.id} showOrg={ruptly} />
                ))}
            {total > PAGE_SIZE && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 14, paddingTop: 6 }}>
                <Button variant="ghost" size="sm" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>
                  {tr('toolPrev')}
                </Button>
                <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  {tr('toolPageOf').replace('{page}', page).replace('{total}', Math.max(1, Math.ceil(total / PAGE_SIZE)))}
                </span>
                <Button variant="ghost" size="sm" disabled={page >= Math.ceil(total / PAGE_SIZE)} onClick={() => setPage(p => p + 1)}>
                  {tr('toolNext')}
                </Button>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
