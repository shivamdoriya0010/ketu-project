import React from 'react'
import { api } from '../api.js'
import { dateOnly, INELIGIBLE_TEXT, rupees } from '../format.js'
import { ErrorBox, Pill, Spinner, useLoad } from '../components/ui.jsx'
import { go } from '../nav.js'

export default function Orders() {
  const { loading, data, error, reload } = useLoad(() => api('/me/orders'))
  if (loading) return <Spinner label="Loading your orders…" />
  if (error) return <ErrorBox error={error} onRetry={reload} />
  const orders = data.orders
  if (!orders.length) return (
    <div className="empty">
      <h2>No orders yet</h2>
      <p className="muted">Orders placed with this mobile number will show up here once they are delivered.</p>
    </div>
  )
  return (
    <>
      <h1>My orders</h1>
      {orders.map((o) => {
        const eligible = o.lines.some((l) => l.eligible)
        return (
          <section className="card" key={o.order_id}>
            <div className="card-head">
              <div>
                <h2>{o.name}</h2>
                <div className="muted small">{o.delivered_at ? `Delivered ${dateOnly(o.delivered_at)}` : 'Not delivered yet'}</div>
              </div>
            </div>
            <ul className="lines">
              {o.lines.map((l) => (
                <li key={l.line_item_id}>
                  <div>
                    <div className="title">{l.title || l.sku}</div>
                    <div className="muted small">Qty {l.quantity}{l.unit_price_paise != null ? ` · ${rupees(l.unit_price_paise)} each` : ''}</div>
                  </div>
                  {l.eligible
                    ? <Pill tone="ok">{l.returnable_quantity} returnable</Pill>
                    : <Pill tone="muted">{INELIGIBLE_TEXT[l.ineligible_reason] || 'Not returnable'}</Pill>}
                </li>
              ))}
            </ul>
            <button className="btn primary block" disabled={!eligible} onClick={() => go(`/return/${o.order_id}`)}>
              {eligible ? 'Request a return' : 'Not eligible for return'}
            </button>
          </section>
        )
      })}
    </>
  )
}
