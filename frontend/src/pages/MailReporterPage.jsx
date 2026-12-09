import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { api } from '../api';
import { useLang } from '../components/LangContext';
import { Button, Card, Badge, CountChip, Input, Overlay, Toast, EmptyState, PageHeader, Tag } from '../components/UI';
import { Icon } from '../components/Icons';
import { MessageBody, CommentItem } from '../components/EmailDetailModal';
import EmailReplies from '../components/EmailReplies';

// --- Constants & Config ---

const EMAIL_STATUS_CONFIG = {
  unchecked: { key: 'mailStatusUnchecked', label: 'Unchecked', color: 'yellow', icon: 'clock' },
  solved:    { key: 'mailStatusSolved',    label: 'Solved',    color: 'green',  icon: 'checkCircle' },
  on_pause:  { key: 'mailStatusPaused',    label: 'Paused',    color: 'blue',   icon: 'play' },
  blocked:   { key: 'mailStatusBlocked',   label: 'Blocked',   color: 'red',    icon: 'alertTriangle' },
};

const STATUS_CYCLE = ['unchecked', 'on_pause', 'blocked', 'solved'];

// AI triage verdicts. Colour only where someone must act (urgent); the rest
// stay muted. "code" is decided without the model (login codes, links).
const TRIAGE = {
  urgent: { key: 'mailTriageUrgent', color: 'red' },
  digest: { key: 'mailTriageDigest', color: 'gray' },
  noise:  { key: 'mailTriageNoise',  color: 'gray' },
  code:   { key: 'mailTriageCode',   color: 'gray' },
};

function TriageBadge({ triage }) {
  const { t: tr } = useLang();
  const cfg = TRIAGE[triage];
  if (!cfg) return null;
  return <Badge color={cfg.color}>{tr(cfg.key)}</Badge>;
}

/** What the model decided, and a way to say what it should have been. */
function TriagePanel({ email, onFeedback }) {
  const { t: tr } = useLang();
  const [saving, setSaving] = useState(false);
  if (!email.triage || email.triage === 'code') return null;
  const current = email.triage_feedback || email.triage;
  const pick = async (v) => {
    if (saving) return;
    setSaving(true);
    try { await onFeedback(email, v === email.triage ? null : v); } finally { setSaving(false); }
  };
  return (
    <section style={{ border: '1px solid var(--border)', borderRadius: 'var(--radius)', padding: 14, display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="t-eyebrow" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon name="sparkles" size={12} /> {tr('mailTriageTitle')}
        </span>
        <TriageBadge triage={email.triage} />
        <span style={{ flex: 1 }} />
        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tr('mailTriageShouldBe')}</span>
        <div style={{ display: 'flex', background: 'var(--surface-sunken)', padding: 2, borderRadius: 'var(--radius-sm)' }}>
          {['urgent', 'digest', 'noise'].map(v => {
            const active = current === v;
            return (
              <button key={v} onClick={() => pick(v)} disabled={saving || active}
                style={{
                  border: 'none', background: active ? 'var(--surface)' : 'transparent',
                  color: active ? 'var(--text)' : 'var(--text-muted)', padding: '4px 10px',
                  fontSize: 11, fontWeight: 700, borderRadius: 'var(--radius-xs)',
                  cursor: active ? 'default' : 'pointer', boxShadow: active ? 'var(--shadow-xs)' : 'none',
                }}>
                {tr(TRIAGE[v].key)}
              </button>
            );
          })}
        </div>
      </div>
      {email.triage_summary && <div style={{ fontSize: 14, fontWeight: 600 }}>{email.triage_summary}</div>}
      {email.triage_action && <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>→ {email.triage_action}</div>}
      {email.triage_feedback && email.triage_feedback !== email.triage && (
        <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tr('mailTriageCorrected')}</div>
      )}
    </section>
  );
}

const MATCH_TYPE_LABELS = {
  keyword: 'Keyword (subject + body)',
  subject_keyword: 'Subject keyword',
  sender: 'Sender address',
  sender_domain: 'Sender domain',
};

// Condition builder vocabulary. Matching is substring-based and folds case and
// ё/е, so a fragment finds the inflected word in either language.
const COND_FIELDS = {
  subject: 'Subject',
  body: 'Body',
  sender: 'Sender',
  recipient: 'Recipient',
  any: 'Anywhere',
};
const COND_OPS = {
  contains: 'contains',
  not_contains: 'does not contain',
  starts_with: 'starts with',
  ends_with: 'ends with',
  equals: 'equals',
  regex: 'matches regex',
};

const SELECT_STYLE = {
  padding: '8px 10px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border)',
  background: 'var(--surface-alt)', color: 'var(--text)', fontFamily: 'inherit', fontSize: 13,
};

/** if/then condition list with a live test against a sample email. */
function ConditionEditor({ conditions, mode, onChange, onMode }) {
  const [sample, setSample] = useState({ subject: '', body: '', sender: '' });
  const [result, setResult] = useState(null);
  const [testing, setTesting] = useState(false);

  const update = (i, key) => e => onChange(conditions.map((c, idx) => (
    idx === i ? { ...c, [key]: e.target.value } : c
  )));
  const remove = i => () => onChange(conditions.filter((_, idx) => idx !== i));
  const add = () => onChange([...conditions, { field: 'subject', op: 'contains', value: '' }]);

  async function runTest() {
    setTesting(true);
    setResult(null);
    try {
      const usable = conditions.filter(c => (c.value || '').trim());
      if (!usable.length) { setResult({ error: 'Add a condition with a value first' }); return; }
      setResult(await api('/mail-reporter/rules/test', {
        method: 'POST',
        body: JSON.stringify({ conditions: usable, match_mode: mode, ...sample }),
      }));
    } catch (e) {
      setResult({ error: e.message || 'Test failed' });
    } finally {
      setTesting(false);
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <label className="t-eyebrow" style={{ margin: 0 }}>Conditions</label>
        <select style={{ ...SELECT_STYLE, padding: '3px 8px', fontSize: 12 }} value={mode} onChange={e => onMode(e.target.value)}>
          <option value="all">match ALL of</option>
          <option value="any">match ANY of</option>
        </select>
      </div>

      {conditions.length === 0 && (
        <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          No conditions — this rule will not match anything until you add one.
        </div>
      )}

      {conditions.map((c, i) => (
        <div key={i} style={{ display: 'grid', gridTemplateColumns: '112px 140px 1fr auto', gap: 6, alignItems: 'center' }}>
          <select style={SELECT_STYLE} value={c.field} onChange={update(i, 'field')}>
            {Object.entries(COND_FIELDS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <select style={SELECT_STYLE} value={c.op} onChange={update(i, 'op')}>
            {Object.entries(COND_OPS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <Input value={c.value} onChange={update(i, 'value')} placeholder={c.op === 'regex' ? 'счёт\\s*№\\s*\\d+' : 'счёт, invoic, …'} />
          <button type="button" onClick={remove(i)} title="Remove" style={{
            background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-muted)',
            fontSize: 16, padding: '0 4px',
          }}>×</button>
          {result?.results?.[i] != null && (
            <div style={{ gridColumn: '1 / -1', fontSize: 11, marginTop: -4,
              color: result.results[i] ? 'var(--success)' : 'var(--text-muted)' }}>
              {result.results[i] ? 'matches the sample' : 'no match in the sample'}
            </div>
          )}
        </div>
      ))}

      <div>
        <Button type="button" variant="ghost" onClick={add}>+ Add condition</Button>
      </div>

      <details style={{ border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)', padding: '8px 10px' }}>
        <summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--text-muted)' }}>
          Test against a sample email
        </summary>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
          <Input label="Subject" value={sample.subject} onChange={e => setSample(s => ({ ...s, subject: e.target.value }))} />
          <Input label="Sender" value={sample.sender} onChange={e => setSample(s => ({ ...s, sender: e.target.value }))} />
          <Input label="Body" value={sample.body} onChange={e => setSample(s => ({ ...s, body: e.target.value }))} />
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Button type="button" variant="ghost" onClick={runTest} disabled={testing}>
              {testing ? '…' : 'Test'}
            </Button>
            {result?.error && <span style={{ fontSize: 12, color: 'var(--danger)' }}>{result.error}</span>}
            {result && !result.error && (
              <span style={{ fontSize: 13, fontWeight: 600, color: result.matched ? 'var(--success)' : 'var(--text-muted)' }}>
                {result.matched ? 'Rule matches' : 'Rule does not match'}
              </span>
            )}
          </div>
        </div>
      </details>
    </div>
  );
}

/** Portal users to DM when the rule fires — needs a linked Telegram account. */
function NotifyPicker({ selected, onChange }) {
  const [users, setUsers] = useState([]);
  useEffect(() => { api('/users').then(d => setUsers(d || [])).catch(() => {}); }, []);

  const toggle = (id) => () => onChange(
    selected.includes(id) ? selected.filter(x => x !== id) : [...selected, id]
  );

  if (!users.length) return null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <label className="t-eyebrow" style={{ margin: 0 }}>Notify in Telegram</label>
      <div style={{
        display: 'flex', flexWrap: 'wrap', gap: 6, maxHeight: 128, overflowY: 'auto',
        border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)', padding: 8,
      }}>
        {users.map(u => {
          const linked = !!u.telegram_chat_id;
          const on = selected.includes(u.id);
          return (
            <button
              key={u.id}
              type="button"
              onClick={toggle(u.id)}
              disabled={!linked}
              title={linked ? '' : 'No Telegram account linked — this user cannot be notified'}
              style={{
                padding: '3px 9px', fontSize: 12, cursor: linked ? 'pointer' : 'not-allowed',
                borderRadius: 'var(--radius-sm)', fontFamily: 'inherit',
                border: `1px solid ${on ? 'var(--accent)' : 'var(--border)'}`,
                background: on ? 'var(--accent)' : 'transparent',
                color: on ? 'var(--accent-on)' : (linked ? 'var(--text-secondary)' : 'var(--text-muted)'),
                opacity: linked ? 1 : 0.55,
              }}
            >{u.display_name || u.username}{linked ? '' : ' · no TG'}</button>
          );
        })}
      </div>
      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
        Each selected user gets a direct message. Mentions above only tag people in the channel post.
      </div>
    </div>
  );
}

// --- Helpers ---

function toUtc(dt) {
  if (!dt) return null;
  const s = dt.endsWith('Z') || dt.includes('+') ? dt : dt + 'Z';
  return new Date(s);
}

function fmtTime(dt) {
  const d = toUtc(dt);
  if (!d) return '—';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
}

function fmtSince(dt) {
  if (!dt) return 'Never';
  const diff = Math.floor((Date.now() - toUtc(dt)) / 1000);
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

// Parse combined "chat_id:thread_id" into parts
function parseTelegramTarget(target) {
  if (!target) return { chatId: '', threadId: '' };
  const idx = target.indexOf(':');
  if (idx < 0) return { chatId: target.trim(), threadId: '' };
  return { chatId: target.slice(0, idx).trim(), threadId: target.slice(idx + 1).trim() };
}

function buildTelegramTarget(chatId, threadId) {
  const c = (chatId || '').trim();
  const t = (threadId || '').trim();
  if (!c) return '';
  return t ? `${c}:${t}` : c;
}

// --- Components ---

// Rule labels carry emoji for Telegram ("🔴 Adobe"); the portal shows plain
// text. A label that is only an emoji falls back to the rule's name.
const EMOJI_RE = /[\p{Extended_Pictographic}\u{FE0F}\u{200D}\u{1F1E6}-\u{1F1FF}]/gu;
export const plainText = (v) => String(v || '').replace(EMOJI_RE, '').replace(/\s+/g, ' ').trim();
export const ruleLabel = (rule) => plainText(rule?.label) || plainText(rule?.name) || rule?.builtin_key || '—';

function RuleBadge({ rule, style }) {
  if (!rule) return null;
  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 6,
      color: 'var(--text-secondary)',
      fontSize: '11px',
      fontWeight: 500,
      whiteSpace: 'nowrap',
      ...style,
    }}>
      <span style={{ width: 6, height: 6, borderRadius: '50%', background: rule.color, flexShrink: 0 }} />
      {ruleLabel(rule)}
    </span>
  );
}

function TelegramTargetFields({ chatId, threadId, onChatId, onThreadId, templates }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
      {templates && templates.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
          <label className="t-eyebrow">From template</label>
          <select
            style={{ padding: '8px 10px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border)', fontSize: '13px', background: 'var(--surface-alt)', color: 'var(--text)', width: '100%', boxSizing: 'border-box', fontFamily: 'inherit' }}
            value=""
            onChange={e => {
              const tpl = templates.find(tp => String(tp.id) === e.target.value);
              if (tpl) { onChatId(tpl.chat_id); onThreadId(tpl.topic_id ? String(tpl.topic_id) : ''); }
            }}
          >
            <option value="">— pick a template to fill fields —</option>
            {templates.map(tp => (
              <option key={tp.id} value={tp.id}>{tp.name}{tp.topic_id ? ` (topic ${tp.topic_id})` : ''}</option>
            ))}
          </select>
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: '8px', alignItems: 'flex-end' }}>
        <Input label="Chat / Channel ID" value={chatId} onChange={e => onChatId(e.target.value)} placeholder="-1001234567890" />
        <Input label="Thread / Topic ID" value={threadId} onChange={e => onThreadId(e.target.value)} placeholder="optional" style={{ width: '110px' }} />
      </div>
    </div>
  );
}

// --- Modals ---

function MailboxModal({ mailbox, onClose, onSave }) {
  const { t: tr } = useLang();
  const isEdit = !!mailbox?.id;
  const parsed = parseTelegramTarget(mailbox?.telegram_target);
  const [form, setForm] = useState({
    email: mailbox?.email || '', password: '',
    subject_filter: mailbox?.subject_filter || 'NONE',
    enabled: mailbox?.enabled ?? true,
    monitor_since: mailbox?.monitor_since || '',
  });
  const [tgChatId, setTgChatId] = useState(parsed.chatId);
  const [tgThreadId, setTgThreadId] = useState(parsed.threadId);
  const [templates, setTemplates] = useState([]);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState('');
  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }));

  useEffect(() => {
    api('/admin/telegram-templates').then(setTemplates).catch(() => {});
  }, []);

  async function submit(e) {
    e.preventDefault(); setSaving(true); setErr('');
    const payload = { ...form, telegram_target: buildTelegramTarget(tgChatId, tgThreadId) };
    if (!payload.password && isEdit) delete payload.password;
    if (!payload.monitor_since) payload.monitor_since = null;
    try {
      const result = isEdit
        ? await api(`/mail-reporter/mailboxes/${mailbox.id}`, { method: 'PATCH', body: JSON.stringify(payload) })
        : await api('/mail-reporter/mailboxes', { method: 'POST', body: JSON.stringify(payload) });
      onSave(result);
    } catch (e) { setErr(e.message || 'Save failed'); }
    finally { setSaving(false); }
  }

  return (
    <Overlay onClose={onClose} title={isEdit ? tr('editMailbox') : tr('addMailbox')}>
      <form onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
        <Input label={tr('emailAddress')} type="email" value={form.email} onChange={set('email')} required disabled={isEdit} />
        <Input label={isEdit ? 'New password (blank = keep current)' : tr('appPassword')} type="password" value={form.password} onChange={set('password')} required={!isEdit} />
        <Input label={tr('subjectFilter')} value={form.subject_filter} onChange={set('subject_filter')} />
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
          <label className="t-eyebrow">Telegram target (default for this mailbox)</label>
          <TelegramTargetFields chatId={tgChatId} threadId={tgThreadId} onChatId={setTgChatId} onThreadId={setTgThreadId} templates={templates} />
        </div>
        <Input label={tr('monitorSince')} type="date" value={form.monitor_since} onChange={set('monitor_since')} />
        <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px', cursor: 'pointer' }}>
          <input type="checkbox" checked={form.enabled} onChange={e => setForm(f => ({ ...f, enabled: e.target.checked }))} />
          <span>{tr('enabled')}</span>
        </label>
        {err && <div style={{ color: 'var(--danger)', fontSize: '13px' }}>{err}</div>}
        <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end' }}>
          <Button variant="ghost" type="button" onClick={onClose}>{tr('cancel')}</Button>
          <Button type="submit" disabled={saving}>{saving ? '…' : (isEdit ? 'Save' : tr('add'))}</Button>
        </div>
      </form>
    </Overlay>
  );
}

function RuleModal({ rule, onClose, onSave, mailboxes = [] }) {
  const { t: tr } = useLang();
  const isEdit = !!rule?.id;
  // After a new rule is created: mail already received that it would have
  // caught — offered once, applied only on a click.
  const [applyOffer, setApplyOffer] = useState(null);   // { rule, matched, moved }
  const [applying, setApplying] = useState(false);
  const isBuiltin = rule?.is_builtin ?? false;
  const isGeneral = rule?.builtin_key === 'general';
  const isBackupAlerts = rule?.builtin_key === 'backup_alerts';
  const matchLocked = isBuiltin && isGeneral;

  const parsedTg = parseTelegramTarget(rule?.telegram_target);
  // A rule matches either through the condition list or the older single-field
  // pair. Existing rules open in whichever form they were written in.
  const [useConditions, setUseConditions] = useState(
    (rule?.conditions?.length ?? 0) > 0 || !isEdit
  );
  const [conditions, setConditions] = useState(
    rule?.conditions?.length ? rule.conditions : [{ field: 'subject', op: 'contains', value: '' }]
  );
  const [matchMode, setMatchMode] = useState(rule?.match_mode || 'all');
  const [notifyIds, setNotifyIds] = useState(rule?.notify_user_ids || []);
  const [form, setForm] = useState({
    name: rule?.name || '',
    match_type: rule?.match_type || 'keyword',
    match_values: rule?.match_values || '',
    label: rule?.label || 'Custom',
    color: rule?.color || '#6b7280',
    hashtag: rule?.hashtag || '',
    mention_users: rule?.mention_users || '',
    include_body: rule?.include_body ?? true,
    priority: rule?.priority ?? 10,
    enabled: rule?.enabled ?? true,
    mailbox_id: rule?.mailbox_id ?? null,
  });
  const [tgChatId, setTgChatId] = useState(parsedTg.chatId);
  const [tgThreadId, setTgThreadId] = useState(parsedTg.threadId);
  const [templates, setTemplates] = useState([]);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState('');
  const set = k => e => setForm(f => ({ ...f, [k]: e.target.value }));

  useEffect(() => {
    api('/admin/telegram-templates').then(setTemplates).catch(() => {});
  }, []);

  async function submit(e) {
    e.preventDefault();
    if (saving) return;          // Enter pressed again while the first save is in flight
    setErr('');
    if (!plainText(form.label)) { setErr('Label needs a name, not just an emoji'); return; }
    setSaving(true);
    const telegram_target = buildTelegramTarget(tgChatId, tgThreadId) || null;
    const usableConditions = conditions.filter(c => (c.value || '').trim());
    const payload = {
      ...form,
      priority: Number(form.priority),
      telegram_target,
      mailbox_id: form.mailbox_id || null,
      notify_user_ids: notifyIds,
      // Sending an empty list clears conditions, so the legacy pair takes over.
      conditions: useConditions ? usableConditions : [],
      match_mode: matchMode,
    };
    if (useConditions) {
      payload.match_values = '';
    }

    if (isBuiltin) {
      const body = isGeneral
        ? (() => { const { name, match_type, match_values, conditions, match_mode, priority, mailbox_id, ...d } = payload; return d; })()
        : (() => { const { ...d } = payload; return d; })();
      try {
        const result = await api(`/mail-reporter/rules/${rule.id}`, { method: 'PATCH', body: JSON.stringify(body) });
        onSave(result);
      } catch (e) { setErr(e.message || 'Save failed'); setSaving(false); }
      return;
    }
    try {
      const result = isEdit
        ? await api(`/mail-reporter/rules/${rule.id}`, { method: 'PATCH', body: JSON.stringify(payload) })
        : await api('/mail-reporter/rules', { method: 'POST', body: JSON.stringify(payload) });
      if (!isEdit && result?.id && result.enabled) {
        const count = await api(`/mail-reporter/rules/${result.id}/apply?dry_run=true`, { method: 'POST' }).catch(() => null);
        if (count?.moved > 0) { setApplyOffer({ rule: result, ...count }); return; }
      }
      onSave(result);
    } catch (e) { setErr(e.message || 'Save failed'); }
    finally { setSaving(false); }
  }

  const applyNow = async () => {
    setApplying(true);
    try {
      await api(`/mail-reporter/rules/${applyOffer.rule.id}/apply?dry_run=false`, { method: 'POST' });
      onSave(applyOffer.rule);
    } catch (e) { setErr(e.message || 'Apply failed'); setApplying(false); }
  };

  if (applyOffer) {
    return (
      <Overlay onClose={() => onSave(applyOffer.rule)} title={tr('mailApplyTitle')}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ fontSize: 14, lineHeight: 1.55, color: 'var(--text)' }}>
            {tr('mailApplyText').replace('{n}', applyOffer.moved).replace('{label}', ruleLabel(applyOffer.rule))}
          </div>
          {applyOffer.matched > applyOffer.moved && (
            <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              {tr('mailApplyKept').replace('{n}', applyOffer.matched - applyOffer.moved)}
            </div>
          )}
          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr('mailApplyNote')}</div>
          {err && <div style={{ fontSize: 12, color: 'var(--danger)' }}>{err}</div>}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <Button variant="ghost" onClick={() => onSave(applyOffer.rule)} disabled={applying}>{tr('mailApplySkip')}</Button>
            <Button variant="primary" onClick={applyNow} disabled={applying}>
              {applying ? '…' : tr('mailApplyDo').replace('{n}', applyOffer.moved)}
            </Button>
          </div>
        </div>
      </Overlay>
    );
  }

  return (
    <Overlay onClose={onClose} title={isEdit ? `Edit Rule${isBuiltin ? (isGeneral ? ' — General' : ' — Built-in') : ''}` : 'Add Routing Rule'}>
      <form onSubmit={submit} style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
        {isBuiltin && (
          <div style={{ background: 'var(--surface-alt)', border: '1px solid var(--border)', borderLeft: '3px solid var(--accent)', borderRadius: 'var(--radius-sm)', padding: '9px 12px', fontSize: '12px', color: 'var(--text-muted)' }}>
            {isGeneral ? 'General is the catch-all rule.' : 'Built-in rule — you can add keywords to extend detection.'}
          </div>
        )}
        <Input label="Name" value={form.name} onChange={set('name')} required disabled={isGeneral} />
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
          <Input label="Label" value={form.label} onChange={set('label')} required placeholder="Adobe" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
            <label className="t-eyebrow">Color</label>
            <div style={{ display: 'flex', gap: '6px' }}>
              <input type="color" value={form.color} onChange={set('color')} style={{ width: '36px', height: '34px', padding: '2px', border: '1px solid var(--border)', background: 'none', cursor: 'pointer' }} />
              <Input value={form.color} onChange={set('color')} placeholder="#6b7280" />
            </div>
          </div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px' }}>
          <Input label="Hashtag" value={form.hashtag} onChange={set('hashtag')} placeholder="#adobe" />
          <Input label="Mentions" value={form.mention_users} onChange={set('mention_users')} placeholder="@user" />
        </div>
        <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '14px', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={form.include_body}
            disabled={isBackupAlerts}
            onChange={e => setForm(f => ({ ...f, include_body: e.target.checked }))}
          />
          <span>
            {isBackupAlerts
              ? 'Backup alerts always send a compact parsed summary'
              : 'Include original email body in Telegram message'}
          </span>
        </label>
        <TelegramTargetFields chatId={tgChatId} threadId={tgThreadId} onChatId={setTgChatId} onThreadId={setTgThreadId} templates={templates} />
        <NotifyPicker selected={notifyIds} onChange={setNotifyIds} />
        {!matchLocked && (
          <>
            <div style={{ display: 'flex', gap: 6 }}>
              {[[true, 'Conditions'], [false, 'Simple keywords']].map(([mode, label]) => (
                <button
                  key={label}
                  type="button"
                  onClick={() => setUseConditions(mode)}
                  style={{
                    padding: '4px 12px', fontSize: 12, fontWeight: 600, cursor: 'pointer',
                    borderRadius: 'var(--radius-sm)', fontFamily: 'inherit',
                    border: `1px solid ${useConditions === mode ? 'var(--accent)' : 'var(--border)'}`,
                    background: useConditions === mode ? 'var(--accent)' : 'transparent',
                    color: useConditions === mode ? 'var(--accent-on)' : 'var(--text-muted)',
                  }}
                >{label}</button>
              ))}
              <span style={{ flex: 1 }} />
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <label className="t-eyebrow" style={{ margin: 0 }}>Priority</label>
                <Input type="number" value={form.priority} onChange={set('priority')} style={{ width: 72 }} />
              </div>
            </div>
            {useConditions ? (
              <ConditionEditor
                conditions={conditions}
                mode={matchMode}
                onChange={setConditions}
                onMode={setMatchMode}
              />
            ) : (
              <>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                  <label className="t-eyebrow">Match type</label>
                  <select style={SELECT_STYLE} value={form.match_type} onChange={set('match_type')}>
                    {Object.entries(MATCH_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </div>
                <Input label="Match values (comma-separated)" value={form.match_values} onChange={set('match_values')} placeholder="keyword1, keyword2" />
              </>
            )}
          </>
        )}
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <Button variant="ghost" type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={saving}>{saving ? '…' : 'Save'}</Button>
        </div>
      </form>
    </Overlay>
  );
}

// --- Internal Page Modules ---

function EmailSidebar({ counts, activeFolder, onSelect, rules, mailboxes }) {
  const { t: tr } = useLang();

  const Item = ({ id, label, icon, count, color, dot }) => (
    <button
      onClick={() => onSelect(id)}
      style={{
        width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px',
        background: activeFolder === id ? 'var(--accent-light)' : 'transparent',
        border: 'none', borderRadius: 'var(--radius-sm)', cursor: 'pointer',
        color: activeFolder === id ? 'var(--accent)' : 'var(--text-secondary)',
        fontSize: '13px', fontWeight: activeFolder === id ? 600 : 500,
        textAlign: 'left', transition: 'all 0.15s ease',
      }}
    >
      {dot
        ? <span style={{ width: 15, display: 'inline-flex', justifyContent: 'center', flexShrink: 0 }}><span style={{ width: 7, height: 7, borderRadius: '50%', background: dot }} /></span>
        : <Icon name={icon} size={15} color={activeFolder === id ? 'var(--accent)' : color || 'var(--text-muted)'} />}
      <span style={{ flex: 1 }}>{label}</span>
      {count > 0 && <CountChip value={count} />}
    </button>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, height: '100%' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        <Item id="inbox" label={tr('mailInbox')} icon="inbox" count={counts.inbox} />
        {counts.triaged && <Item id="urgent" label={tr('mailUrgentFolder')} icon="alertTriangle" count={counts.urgent} />}
        <Item id="unrouted" label={tr('mailUnrouted')} icon="filter" count={counts.unrouted} />
        <Item id="archive" label={tr('mailArchive')} icon="archive" />
        <Item id="sent" label={tr('mailSentFolder')} icon="send" />
      </div>

      <div style={{ height: 1, background: 'var(--border-light)', margin: '4px 0' }} />

      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <div className="t-eyebrow" style={{ padding: '0 12px', marginBottom: 4 }}>{tr('mailCategories')}</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
          {rules.filter(r => r.builtin_key !== 'general').map(r => (
            <Item key={r.id} id={`rule:${r.id}`} label={ruleLabel(r)} dot={r.color} count={counts[`rule:${r.id}`]} />
          ))}
        </div>
      </div>

      {mailboxes.length > 0 && (
        <div style={{ marginTop: 'auto', paddingTop: 12 }}>
          <div className="t-eyebrow" style={{ padding: '0 12px', marginBottom: 6 }}>{tr('mailMailboxes')}</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, padding: '0 12px' }}>
            {mailboxes.map(mb => (
              <div key={mb.id} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '11px', color: 'var(--text-muted)' }}>
                <span style={{ width: 6, height: 6, borderRadius: '50%', background: mb.enabled ? 'var(--success)' : 'var(--text-muted)' }} />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{mb.email}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function EmailList({ emails, activeId, onSelect, loading, ruleMap, hideStatus }) {
  const { t: tr } = useLang();
  if (loading) return <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-muted)' }}>{tr('mailLoading')}</div>;
  if (emails.length === 0) return (
    <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <EmptyState icon={<Icon name="mail" size={32} />} title={tr('mailNoMessages')} subtitle={tr('mailNoMessagesDesc')} />
    </div>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      {emails.map(em => {
        const rule = em.rule_id ? ruleMap[em.rule_id] : null;
        const status = EMAIL_STATUS_CONFIG[em.status] || EMAIL_STATUS_CONFIG.unchecked;
        return (
          <div
            key={em.id}
            onClick={() => onSelect(em)}
            style={{
              padding: '12px 16px', borderBottom: '1px solid var(--border-light)', cursor: 'pointer',
              background: activeId === em.id ? 'var(--surface-alt)' : 'transparent',
              transition: 'background 0.1s ease', position: 'relative',
            }}
          >
            {activeId === em.id && <div style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: 3, background: 'var(--accent)' }} />}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 4 }}>
              <div style={{ fontSize: '11px', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>{fmtTime(em.received_at || em.created_at)}</div>
              {em.comment_count > 0 && (
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 4, fontSize: '11px',
                  color: 'var(--accent)', fontWeight: 700, background: 'var(--accent-light)',
                  padding: '1px 8px', borderRadius: 10,
                }}>
                  <Icon name="message" size={11} /> {em.comment_count}
                </div>
              )}
            </div>
            <div style={{ fontWeight: 600, fontSize: '13.5px', marginBottom: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: activeId === em.id ? 'var(--text)' : 'var(--text-secondary)' }}>
              {em.subject || '(no subject)'}
            </div>
            <div style={{ fontSize: '12px', color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginBottom: 6 }}>
              {em.sender}
            </div>
            {em.triage_summary && (
              <div style={{ fontSize: '12px', color: 'var(--text-secondary)', marginBottom: 6, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                {em.triage_summary}
              </div>
            )}
            {em.last_comment && (
              <div style={{
                display: 'flex', alignItems: 'center', gap: 5, marginBottom: 6,
                fontSize: '11.5px', color: 'var(--accent)',
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>
                <Icon name="message" size={10} />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{em.last_comment}</span>
              </div>
            )}
            {em.reply_count > 0 && (
              <div style={{
                display: 'flex', alignItems: 'center', gap: 5, marginBottom: 6,
                fontSize: '11px', color: 'var(--success)', fontWeight: 600,
              }}>
                <Icon name="send" size={10} />
                {tr('mailReplied')}{em.reply_count > 1 ? ` ×${em.reply_count}` : ''}
              </div>
            )}
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              {rule ? <RuleBadge rule={rule} /> : <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>{tr('mailGeneral')}</span>}
              {em.triage && em.triage !== 'code' && <TriageBadge triage={em.triage} />}
              <span style={{ flex: 1 }} />
              {/* In Inbox every row is unchecked — only show a state that differs. */}
              {em.status !== hideStatus && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4, color: em.status === 'blocked' ? 'var(--danger)' : 'var(--text-muted)', fontSize: '11px', fontWeight: 500 }}>
                  <Icon name={status.icon} size={11} />
                  {tr(status.key)}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function SentList({ replies, loading, activeId, onSelect }) {
  const { t: tr } = useLang();
  if (loading) return <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-muted)' }}>{tr('mailLoading')}</div>;
  if (replies.length === 0) return (
    <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <EmptyState icon={<Icon name="send" size={32} />} title={tr('mailSentNothing')} subtitle={tr('mailSentNothingDesc')} />
    </div>
  );
  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      {replies.map(r => (
        <div
          key={r.id}
          onClick={() => onSelect(r.email_id)}
          style={{
            padding: '12px 16px', borderBottom: '1px solid var(--border-light)', cursor: 'pointer',
            background: activeId === r.email_id ? 'var(--surface-alt)' : 'transparent',
            transition: 'background 0.1s ease', position: 'relative',
          }}
        >
          {activeId === r.email_id && <div style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: 3, background: 'var(--accent)' }} />}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
            <span style={{
              fontSize: '10px', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.05em',
              color: r.status === 'failed' ? 'var(--danger)' : 'var(--success)',
              display: 'flex', alignItems: 'center', gap: 4,
            }}>
              <Icon name={r.status === 'failed' ? 'alertTriangle' : 'send'} size={10} />
              {r.status === 'failed' ? tr('mailFailedTag') : tr('mailSentTag')}
            </span>
            <span style={{ fontSize: '11px', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>{fmtTime(r.created_at)}</span>
          </div>
          <div style={{ fontWeight: 600, fontSize: '13.5px', marginBottom: 3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--text-secondary)' }}>
            {r.subject || '(no subject)'}
          </div>
          <div style={{ fontSize: '12px', color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            → {r.to_addr} · {r.username || '—'}
          </div>
        </div>
      ))}
    </div>
  );
}

function EmailDetail({ email, ruleMap, onStatusChange, onAddComment, onCommentDeleted, onError, onTriageFeedback, user }) {
  const { t: tr } = useLang();
  const [commentText, setCommentText] = useState('');
  const [comments, setComments] = useState([]);
  const [loadingComments, setLoadingComments] = useState(false);
  const [savingComment, setSavingComment] = useState(false);
  const [updatingStatus, setUpdatingStatus] = useState(false);

  const loadComments = useCallback(async () => {
    if (!email) return;
    setLoadingComments(true);
    try { const data = await api(`/mail-reporter/emails/${email.id}/comments`); setComments(data); }
    catch {} finally { setLoadingComments(false); }
  }, [email]);

  useEffect(() => { loadComments(); }, [loadComments]);

  const saveComment = async (id, text) => {
    try {
      const updated = await api(`/mail-reporter/emails/${email.id}/comments/${id}`, {
        method: 'PATCH', body: JSON.stringify({ text }),
      });
      setComments(prev => prev.map(c => (c.id === id ? updated : c)));
    } catch (e) { onError?.(e.message); throw e; }
  };

  const deleteComment = async (id) => {
    try {
      await api(`/mail-reporter/emails/${email.id}/comments/${id}`, { method: 'DELETE' });
      setComments(prev => prev.filter(c => c.id !== id));
      onCommentDeleted?.(email);
    } catch (e) { onError?.(e.message); }
  };

  if (!email) return (
    <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <EmptyState icon={<Icon name="mail" size={48} />} title={tr('mailSelectEmail')} subtitle={tr('mailSelectEmailDesc')} />
    </div>
  );

  const rule = email.rule_id ? ruleMap[email.id] : null;
  const status = EMAIL_STATUS_CONFIG[email.status] || EMAIL_STATUS_CONFIG.unchecked;

  const handleStatus = async (next) => {
    setUpdatingStatus(true);
    await onStatusChange(email, next);
    setUpdatingStatus(false);
  };

  const handleComment = async (e) => {
    e.preventDefault();
    if (!commentText.trim()) return;
    setSavingComment(true);
    try {
      const c = await onAddComment(email, commentText.trim());
      setComments(prev => [...prev, c]);
      setCommentText('');
    } catch {}
    finally { setSavingComment(false); }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {/* Header */}
      <section>
        <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
          {email.rule_id ? <RuleBadge rule={ruleMap[email.rule_id]} /> : <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>{tr('mailGeneral')}</span>}
          {email.extracted_code && <Tag>Code: {email.extracted_code}</Tag>}
          <span style={{ flex: 1 }} />
          <div style={{ display: 'flex', background: 'var(--surface-sunken)', padding: 2, borderRadius: 'var(--radius-sm)' }}>
            {STATUS_CYCLE.map(s => {
              const cfg = EMAIL_STATUS_CONFIG[s];
              const isActive = email.status === s;
              return (
                <button
                  key={s}
                  onClick={() => handleStatus(s)}
                  disabled={updatingStatus || isActive}
                  style={{
                    border: 'none', background: isActive ? 'var(--surface)' : 'transparent',
                    color: isActive ? `var(--${cfg.color})` : 'var(--text-muted)',
                    padding: '4px 10px', fontSize: '11px', fontWeight: 700,
                    borderRadius: 'var(--radius-xs)', cursor: isActive ? 'default' : 'pointer',
                    display: 'flex', alignItems: 'center', gap: 4, transition: 'all 0.1s ease',
                    boxShadow: isActive ? 'var(--shadow-xs)' : 'none',
                  }}
                >
                  <Icon name={cfg.icon} size={11} />
                  {tr(cfg.key)}
                </button>
              );
            })}
          </div>
        </div>

        <h2 style={{ fontSize: '20px', fontWeight: 700, lineHeight: 1.3, margin: '0 0 16px' }}>{email.subject || '(no subject)'}</h2>

        <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '8px 16px', fontSize: '13px' }}>
          <span className="t-eyebrow">{tr('mailFrom')}</span>
          <span style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>{email.sender}</span>
          <span className="t-eyebrow">{tr('mailMailboxLbl')}</span>
          <span style={{ color: 'var(--text-secondary)' }}>{email.mailbox_email}</span>
          <span className="t-eyebrow">{tr('mailReceived')}</span>
          <span style={{ color: 'var(--text-secondary)' }}>{new Date(email.received_at || email.created_at).toLocaleString()}</span>
        </div>
      </section>

      <TriagePanel email={email} onFeedback={onTriageFeedback} />

      {/* Message Body */}
      <section style={{ background: 'var(--surface-alt)', border: '1px solid var(--border)', borderRadius: 'var(--radius)', padding: '16px', display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="t-eyebrow" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon name="mail" size={12} /> {tr('mailMessageBody')}
        </div>
        <MessageBody body={email.body} />
      </section>

      <div style={{ height: 1, background: 'var(--border-light)' }} />

      {/* Outbound replies */}
      <EmailReplies
        emailId={email.id}
        sender={email.sender}
        mailboxEmail={email.mailbox_email}
        onError={(message) => window.alert(message)}
      />

      <div style={{ height: 1, background: 'var(--border-light)' }} />

      {/* Internal Activity */}
      <section style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        <div className="t-eyebrow" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon name="message" size={12} /> {tr('mailActivity')}{comments.length > 0 ? ` (${comments.length})` : ''}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {loadingComments ? (
            <div style={{ color: 'var(--text-muted)', fontSize: '13px' }}>{tr('mailLoadingHistory')}</div>
          ) : comments.length === 0 ? (
            <div style={{ padding: '20px', background: 'var(--surface-alt)', borderRadius: 'var(--radius)', border: '1px dashed var(--border)', textAlign: 'center', color: 'var(--text-muted)', fontSize: '13px' }}>
              {tr('mailNoComments')}
            </div>
          ) : (
            comments.map(c => (
              <CommentItem key={c.id} c={c} me={user} onSave={saveComment} onDelete={deleteComment} />
            ))
          )}
        </div>

        <form onSubmit={handleComment} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <textarea
            value={commentText}
            onChange={e => setCommentText(e.target.value)}
            placeholder={tr('mailWriteComment')}
            style={{
              width: '100%', padding: '10px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border)',
              background: 'var(--surface-alt)', color: 'var(--text)', fontSize: '13px', fontFamily: 'inherit',
              resize: 'none', minHeight: '80px', outline: 'none'
            }}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button type="submit" size="sm" disabled={savingComment || !commentText.trim()} icon="send">
              {savingComment ? tr('mailSaving') : tr('mailPostComment')}
            </Button>
          </div>
        </form>
      </section>
    </div>
  );
}

// --- Main Page ---

export default function MailReporterPage({ user, initialEmailId }) {
  const { t: tr } = useLang();
  const isAdmin = user?.role === 'admin' || user?.role === 'manager';

  const [mailboxes, setMailboxes] = useState([]);
  const [emails, setEmails] = useState([]);
  const [rules, setRules] = useState([]);
  const [loading, setLoading] = useState(true);
  const [emailsLoading, setEmailsLoading] = useState(false);
  const [activeFolder, setActiveFolder] = useState('inbox');
  const [selectedEmail, setSelectedEmail] = useState(null);
  const [toast, setToast] = useState(null);

  const [showMailboxModal, setShowMailboxModal] = useState(false);
  const [showRuleModal, setShowRuleModal] = useState(false);

  const ruleMap = useMemo(() => Object.fromEntries(rules.map(r => [r.id, r])), [rules]);

  const showToast = (message, type = 'success') => { setToast({ message, type }); setTimeout(() => setToast(null), 3500); };

  const loadData = useCallback(async () => {
    try {
      const [uEmails, uMailboxes, uRules] = await Promise.all([
        api('/mail-reporter/emails?limit=500'),
        isAdmin ? api('/mail-reporter/mailboxes') : Promise.resolve([]),
        isAdmin ? api('/mail-reporter/rules') : Promise.resolve([]),
      ]);
      setEmails(uEmails || []);
      setMailboxes(uMailboxes || []);
      setRules(uRules || []);
    } catch (e) {
      showToast(e.message, 'error');
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => {
    loadData();
    const i = setInterval(loadData, 30000);
    return () => clearInterval(i);
  }, [loadData]);

  const filteredEmails = useMemo(() => {
    if (activeFolder === 'inbox') return emails.filter(e => e.status !== 'solved');
    if (activeFolder === 'urgent') return emails.filter(e => e.triage === 'urgent' && e.status !== 'solved');
    if (activeFolder === 'unrouted') return emails.filter(e => !e.rule_id && e.status !== 'solved');
    if (activeFolder === 'archive') return emails.filter(e => e.status === 'solved');
    if (activeFolder.startsWith('rule:')) {
      const rid = parseInt(activeFolder.split(':')[1]);
      return emails.filter(e => e.rule_id === rid);
    }
    return emails;
  }, [emails, activeFolder]);

  const counts = useMemo(() => {
    const c = { inbox: 0, unrouted: 0, urgent: 0, triaged: false };
    emails.forEach(e => {
      if (e.triage) c.triaged = true;
      if (e.triage === 'urgent' && e.status !== 'solved') c.urgent++;
      if (e.status !== 'solved') {
        c.inbox++;
        if (!e.rule_id) c.unrouted++;
        if (e.rule_id) {
          const key = `rule:${e.rule_id}`;
          c[key] = (c[key] || 0) + 1;
        }
      }
    });
    return c;
  }, [emails]);

  const pickEmail = async (email) => {
    if (!email) { setSelectedEmail(null); return; }
    setSelectedEmail(email);
    try {
      const full = await api(`/mail-reporter/emails/${email.id}`);
      setSelectedEmail(prev => prev?.id === full.id ? full : prev);
    } catch (e) { showToast(e.message, 'error'); }
  };

  /* Deep link #mail/<id> — load that email straight into the detail pane */
  useEffect(() => {
    if (!initialEmailId || !/^\d+$/.test(String(initialEmailId))) return;
    api(`/mail-reporter/emails/${initialEmailId}`)
      .then(full => setSelectedEmail(full))
      .catch(() => showToast(`Email #${initialEmailId} not found`, 'error'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialEmailId]);

  /* Keep the URL shareable: #mail/<id> follows the open email */
  const hadEmail = useRef(false);
  useEffect(() => {
    if (selectedEmail?.id) {
      hadEmail.current = true;
      window.history.replaceState(null, '', `/#mail/${selectedEmail.id}`);
    } else if (hadEmail.current) {
      window.history.replaceState(null, '', '/#mail');
    }
  }, [selectedEmail?.id]);

  // Sent view — outbound replies log
  const [sentReplies, setSentReplies] = useState([]);
  const [sentLoading, setSentLoading] = useState(false);
  useEffect(() => {
    if (activeFolder !== 'sent') return;
    setSentLoading(true);
    api('/mail-reporter/replies?limit=150')
      .then(d => setSentReplies(d || []))
      .catch(e => showToast(e.message, 'error'))
      .finally(() => setSentLoading(false));
  }, [activeFolder]);

  const handleStatusChange = async (email, status) => {
    try {
      const updated = await api(`/mail-reporter/emails/${email.id}`, { method: 'PATCH', body: JSON.stringify({ status }) });
      setEmails(prev => prev.map(e => e.id === updated.id ? updated : e));
      if (selectedEmail?.id === email.id) {
        setSelectedEmail(prev => ({ ...updated, body: prev?.body }));
      }
      showToast('Status updated');
    } catch (e) { showToast(e.message, 'error'); }
  };

  const handleTriageFeedback = async (email, feedback) => {
    try {
      const updated = await api(`/mail-reporter/emails/${email.id}/triage`, { method: 'PATCH', body: JSON.stringify({ feedback }) });
      setEmails(prev => prev.map(e => e.id === updated.id ? { ...e, ...updated } : e));
      setSelectedEmail(prev => prev?.id === updated.id ? { ...prev, ...updated } : prev);
      showToast(tr('mailTriageThanks'));
    } catch (e) { showToast(e.message, 'error'); }
  };

  const handleAddComment = async (email, text) => {
    try {
      const c = await api(`/mail-reporter/emails/${email.id}/comments`, { method: 'POST', body: JSON.stringify({ text }) });
      setEmails(prev => prev.map(e => e.id === email.id ? { ...e, comment_count: (e.comment_count || 0) + 1 } : e));
      return c;
    } catch (e) { showToast(e.message, 'error'); throw e; }
  };

  const pollNow = async () => {
    try {
      await api('/mail-reporter/poll-now', { method: 'POST' });
      showToast('Sync triggered…');
      setTimeout(loadData, 5000);
    } catch (e) { showToast(e.message, 'error'); }
  };

  return (
    <div style={{ height: 'calc(100vh - 120px)', display: 'flex', flexDirection: 'column', gap: 20 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}

      {/* Action Bar */}
      <PageHeader
        title={tr('mailTitle')}
        count={emails.length}
        actions={<>
          {isAdmin && <Button variant="secondary" size="sm" icon="settings" onClick={() => setShowRuleModal(true)}>Rules</Button>}
          {isAdmin && <Button variant="secondary" size="sm" icon="plus" onClick={() => setShowMailboxModal(true)}>Mailbox</Button>}
          <Button variant="primary" size="sm" icon="refresh" onClick={pollNow}>Sync IMAP</Button>
        </>}
      />

      <div style={{ flex: 1, display: 'flex', gap: 2, background: 'var(--border-light)', borderRadius: 'var(--radius)', overflow: 'hidden', border: '1px solid var(--border)' }}>
        {/* Sidebar */}
        <div style={{ width: 220, background: 'var(--surface)', padding: 12, overflowY: 'auto' }}>
          <EmailSidebar counts={counts} activeFolder={activeFolder} onSelect={setActiveFolder} rules={rules} mailboxes={mailboxes} />
        </div>

        {/* List */}
        <div style={{ width: 380, background: 'var(--bg)', overflowY: 'auto', borderRight: '1px solid var(--border-light)', display: 'flex', flexDirection: 'column' }}>
          {activeFolder === 'sent' ? (
            <SentList replies={sentReplies} loading={sentLoading} activeId={selectedEmail?.id} onSelect={(emailId) => pickEmail({ id: emailId })} />
          ) : (
            <EmailList emails={filteredEmails} activeId={selectedEmail?.id} onSelect={pickEmail} loading={loading} ruleMap={ruleMap}
              hideStatus={['inbox', 'unrouted', 'urgent'].includes(activeFolder) || activeFolder.startsWith('rule:') ? 'unchecked' : activeFolder === 'archive' ? 'solved' : null} />
          )}
        </div>

        {/* Detail */}
        <div style={{ flex: 1, background: 'var(--surface)', padding: 24, overflowY: 'auto', display: 'flex', flexDirection: 'column' }}>
          <EmailDetail
            email={selectedEmail}
            ruleMap={ruleMap}
            onStatusChange={handleStatusChange}
            onAddComment={handleAddComment}
            onCommentDeleted={(em) => setEmails(prev => prev.map(e => e.id === em.id ? { ...e, comment_count: Math.max(0, (e.comment_count || 1) - 1) } : e))}
            onError={(m) => showToast(m, 'error')}
            onTriageFeedback={handleTriageFeedback}
            user={user}
          />
        </div>
      </div>

      {showMailboxModal && <MailboxModal onClose={() => setShowMailboxModal(false)} onSave={loadData} />}
      {showRuleModal && <RuleModal mailboxes={mailboxes} onClose={() => setShowRuleModal(false)} onSave={loadData} />}
    </div>
  );
}
