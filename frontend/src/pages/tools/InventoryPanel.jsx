import { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { api } from '../../api';
import { Button, EmptyState, Select, Toast, PageHeader, Tabs } from '../../components/UI';
import { Icon } from '../../components/Icons';
import { useLang } from '../../components/LangContext';
import DeviceList from '../../components/DeviceList';
import DeviceFormModal from '../../components/DeviceFormModal';
import DeviceDetailModal from '../../components/DeviceDetailModal';
import HandoverPanel from './HandoverPanel';
import DisposalPanel from './DisposalPanel';
// The map pulls in Konva (canvas engine) — load it only when the tab opens.
const OfficeMapPanel = lazy(() => import('./OfficeMapPanel'));
const InvoiceScreen = lazy(() => import('./purchases/InvoiceScreen'));

const PAGE_SIZE = 20;

// Devices, the office map and handovers in one place:
// #inventory, #inventory/map[/<plan>], #inventory/handover[/devices/1,2],
// #inventory/disposal[/devices/1,2], #inventory/invoice (same screen as Finances).
export default function InventoryPanel({ user, subPath, navigate, pendingHandovers }) {
  const { lang, t: tr } = useLang();
  const [section, ...rest] = (subPath || '').split('/');
  const canEdit = user?.role === 'admin' || user?.role === 'manager';
  const tab = ['handover', 'map'].includes(section) || (canEdit && ['disposal', 'invoice'].includes(section)) ? section : 'devices';
  const goTab = (id) => navigate(id === 'devices' ? 'inventory' : `inventory/${id}`);
  const [enabled, setEnabled] = useState(null); // null = loading
  const [q, setQ] = useState('');
  const [site, setSite] = useState('');
  const [role, setRole] = useState('');
  const [status, setStatus] = useState('');
  const [devices, setDevices] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [lookups, setLookups] = useState({ deviceTypes: [], sites: [], roles: [] });
  const [editing, setEditing] = useState(null); // null | 'new' | device object
  const [viewing, setViewing] = useState(null); // device id being read
  const [deviceClass, setDeviceClass] = useState('');   // '' | hardware | software | subscription
  const [toast, setToast] = useState(null);

  useEffect(() => {
    api('/tools/status').then(d => setEnabled(!!d?.netbox)).catch(() => setEnabled(false));
  }, []);

  useEffect(() => {
    if (!enabled) return;
    Promise.all([
      api('/tools/inventory/device-types'),
      api('/tools/inventory/sites'),
      api('/tools/inventory/device-roles'),
    ]).then(([deviceTypes, sites, roles]) => setLookups({ deviceTypes, sites, roles })).catch(() => {});
  }, [enabled]);

  const load = useCallback(async () => {
    if (!enabled) return;
    setLoading(true);
    try {
      const params = new URLSearchParams({ page, page_size: PAGE_SIZE });
      if (q) params.set('q', q);
      if (site) params.set('site', site);
      if (role) params.set('role', role);
      if (status) params.set('status', status);
      if (deviceClass) params.set('device_class', deviceClass);
      // NetBox's q already covers name, serial and asset tag, which is what
      // someone scanning a sticker wants. The exact serial=/asset_tag= filters
      // exist on the API for the handover matcher, where a near-miss is wrong.
      const d = await api(`/tools/inventory/devices?${params}`);
      setDevices(d.items);
      setTotal(d.total);
    } catch (err) {
      setToast({ message: err.message, type: 'error' });
    } finally {
      setLoading(false);
    }
  }, [enabled, page, q, site, role, status, deviceClass]);

  useEffect(() => { load(); }, [load]);

  const onSearchSubmit = (e) => { e.preventDefault(); setPage(1); load(); };

  const onSaved = () => {
    setEditing(null);
    setToast({ message: tr('invSaved'), type: 'success' });
    load();
  };

  if (enabled === null) return null;

  const header = (
    <PageHeader
      title={tr('invTitle')}
      subtitle={tab === 'handover' ? tr('handoverSubtitle') : tab === 'map' ? tr('mapSubtitle')
        : tab === 'disposal' ? tr('dspSubtitle') : tab === 'invoice' ? tr('invInvoiceSubtitle') : tr('invSubtitle')}
      actions={canEdit && enabled && tab === 'devices' && (<>
        <Button type="button" variant="secondary" icon="paperclip" onClick={() => goTab('invoice')}>
          {tr('invByInvoice')}
        </Button>
        <Button type="button" variant="primary" icon="plus" onClick={() => setEditing('new')}>
          {tr('invNewDevice')}
        </Button>
      </>)}
    >
      <Tabs
        tabs={[
          { id: 'devices', label: tr('invTabDevices') },
          { id: 'map', label: tr('invTabMap') },
          { id: 'handover', label: pendingHandovers ? `${tr('invTabHandover')} (${pendingHandovers})` : tr('invTabHandover') },
          ...(canEdit ? [{ id: 'disposal', label: tr('invTabDisposal') }] : []),
        ]}
        active={tab === 'invoice' ? 'devices' : tab}
        onChange={goTab}
      />
    </PageHeader>
  );

  // Free-text handovers work without NetBox, so that tab never depends on it.
  if (tab === 'handover') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {header}
        <div style={{ maxWidth: 780 }}><HandoverPanel subPath={rest.join('/')} /></div>
      </div>
    );
  }

  if (tab === 'disposal' || tab === 'invoice') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {header}
        {enabled === false ? (
          <EmptyState icon={<Icon name="box" size={40} />} title={tr('invNotConfigured')} subtitle={tr('invNotConfiguredDesc')} />
        ) : tab === 'disposal' ? (
          <div style={{ maxWidth: 780 }}><DisposalPanel subPath={rest.join('/')} user={user} /></div>
        ) : (
          <Suspense fallback={null}>
            <InvoiceScreen navigate={navigate} onCancel={() => goTab('devices')} backLabel={tr('invBackToDevices')} />
          </Suspense>
        )}
      </div>
    );
  }

  if (tab === 'map') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {header}
        <Suspense fallback={null}>
          <OfficeMapPanel user={user} subPath={rest.join('/')} navigate={navigate} />
        </Suspense>
      </div>
    );
  }

  if (enabled === false) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {header}
        <EmptyState
          icon={<Icon name="box" size={40} />}
          title={tr('invNotConfigured')}
          subtitle={tr('invNotConfiguredDesc')}
        />
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}
      {viewing && (
        <DeviceDetailModal
          deviceId={viewing}
          canEdit={canEdit}
          onClose={() => setViewing(null)}
          onEdit={(d) => { setViewing(null); setEditing(d); }}
          onDispose={(d) => { setViewing(null); navigate(`inventory/disposal/devices/${d.id}`); }}
        />
      )}
      {editing && (
        <DeviceFormModal
          device={editing === 'new' ? null : editing}
          lookups={lookups}
          onClose={() => setEditing(null)}
          onSaved={onSaved}
        />
      )}

      {header}

      <form onSubmit={onSearchSubmit} style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <div style={{ flex: '1 1 220px', display: 'flex', flexDirection: 'column', gap: 5 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <label className="t-eyebrow" style={{ marginBottom: 0 }}>{tr('invSearch')}</label>
            <span 
              title={lang === 'ru' ? "Поиск сопоставляет название, серийный номер или инвентарную метку" : "Search matches name, serial number, or asset tag"} 
              style={{ 
                cursor: 'help', 
                fontSize: 10, 
                color: 'var(--text-muted)',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 14,
                height: 14,
                borderRadius: '50%',
                background: 'var(--surface-alt)',
                border: '1px solid var(--border-light)',
                fontWeight: 'bold',
                lineHeight: 1
              }}
            >
              ?
            </span>
          </div>
          <input
            value={q} onChange={e => setQ(e.target.value)}
            placeholder={tr('invSearchPlaceholder')}
            style={{
              padding: '8px 11px', border: '1px solid var(--border)', borderRadius: 'var(--radius-sm)',
              fontSize: 13, background: 'var(--surface-alt)', color: 'var(--text)', outline: 'none',
            }}
          />
        </div>
        <Select label={tr('invFieldSite')} value={site} onChange={e => setSite(e.target.value)} style={{ minWidth: 140 }}>
          <option value="">{tr('invFilterAll')}</option>
          {lookups.sites.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
        </Select>
        <Select label={tr('invFieldRole')} value={role} onChange={e => setRole(e.target.value)} style={{ minWidth: 140 }}>
          <option value="">{tr('invFilterAll')}</option>
          {lookups.roles.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
        </Select>
        <Select label={tr('invFieldClass')} value={deviceClass} onChange={e => { setPage(1); setDeviceClass(e.target.value); }} style={{ minWidth: 130 }}>
          <option value="">{tr('invFilterAll')}</option>
          <option value="hardware">{tr('invClassHardware')}</option>
          <option value="software">{tr('invClassSoftware')}</option>
          <option value="subscription">{tr('invClassSubscription')}</option>
        </Select>
        <Select label={tr('invFieldStatus')} value={status} onChange={e => setStatus(e.target.value)} style={{ minWidth: 130 }}>
          <option value="">{tr('invFilterAll')}</option>
          <option value="active">Active</option>
          <option value="offline">Offline</option>
          <option value="planned">Planned</option>
          <option value="staged">Staged</option>
          <option value="failed">Failed</option>
          <option value="inventory">Inventory</option>
          <option value="decommissioning">Decommissioning</option>
        </Select>
        <Button type="submit" variant="secondary" icon="search">{tr('invSearchBtn')}</Button>
      </form>

      <DeviceList devices={devices} onSelect={(d) => setViewing(d.id)} />

      {total > PAGE_SIZE && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 14 }}>
          <Button variant="ghost" size="sm" disabled={page <= 1 || loading} onClick={() => setPage(p => p - 1)}>
            {tr('toolPrev')}
          </Button>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {tr('toolPageOf').replace('{page}', page).replace('{total}', Math.max(1, Math.ceil(total / PAGE_SIZE)))}
          </span>
          <Button variant="ghost" size="sm" disabled={page >= Math.ceil(total / PAGE_SIZE) || loading} onClick={() => setPage(p => p + 1)}>
            {tr('toolNext')}
          </Button>
        </div>
      )}
    </div>
  );
}
