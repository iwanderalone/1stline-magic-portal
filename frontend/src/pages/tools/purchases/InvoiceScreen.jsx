import { useCallback, useEffect, useState } from 'react';
import { api } from '../../../api';
import { Toast } from '../../../components/UI';
import { CategoryContext, CurrencyContext } from './shared';
import InvoiceBulk from './InvoiceBulk';

// What the invoice screens need from Purchases (budgets, cards, vendors…).
export const loadPurchaseLookups = () => Promise.all([
  api('/purchases/meta'), api('/purchases/departments'), api('/purchases/cards'), api('/users/'),
  api('/purchases/vendors'),
]).then(([meta, departments, cards, users, vendors]) => ({
  meta, departments, cards, vendors: vendors || [],
  users: (users || []).filter(u => u.is_active !== false && ['admin', 'manager', 'engineer'].includes(u.role))
    .sort((a, b) => (a.display_name || a.username).localeCompare(b.display_name || b.username)),
}));

/** "Add by invoice" outside Finances (Inventory → #inventory/invoice): the
 *  same screen, with its own lookups and contexts. */
export default function InvoiceScreen({ navigate, onCancel, backLabel }) {
  const [lookups, setLookups] = useState(null);
  const [toast, setToast] = useState(null);
  const [cur, setCur] = useState(() => {
    try { return localStorage.getItem('purchasesCurrency') === 'USD' ? 'USD' : 'AED'; } catch { return 'AED'; }
  });
  useEffect(() => {
    loadPurchaseLookups().then(setLookups).catch(err => setToast({ message: err.message, type: 'error' }));
  }, []);
  const showToast = useCallback((t) => setToast(t), []);
  return (
    <>
      {toast && <Toast {...toast} onClose={() => setToast(null)} />}
      {lookups && (
        <CurrencyContext.Provider value={{ cur, setCur }}>
          <CategoryContext.Provider value={lookups.meta.categories}>
            <InvoiceBulk lookups={lookups} navigate={navigate} onToast={showToast}
              onCancel={onCancel} backLabel={backLabel} />
          </CategoryContext.Provider>
        </CurrencyContext.Provider>
      )}
    </>
  );
}
