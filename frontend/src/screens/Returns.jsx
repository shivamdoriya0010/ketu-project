import React from 'react'
import { api } from '../api.js'
import { dateOnly, rupees, STATUS } from '../format.js'
import { ErrorBox, Pill, Spinner, useLoad } from '../components/ui.jsx'
import { go } from '../nav.js'

export default function Returns() {
  const { loading, data, error, reload } = useLoad(() => api('/me/tickets'))
  if (loading) return <Spinner label="Loading your returns…" />
  if (error) return <ErrorBox error={error} onRetry={reload} />
  if (!data.tickets.length) return <div className="empty"><h2>No returns yet</h2><p className="muted">When you request a return, you can track it here.</p></div>
  return (
    <>
      <h1>My returns</h1>
      {data.tickets.map((t) => (
        <button className="card tap" key={t.id} onClick={() => go(`/returns/${t.id}`)}>
          <div className="row">
            <strong>Return #{t.id}</strong>
            <Pill tone={STATUS[t.status].tone}>{STATUS[t.status].label}</Pill>
          </div>
          <div className="muted small">Order {t.order_name} · {dateOnly(t.created_at)}</div>
          <div className="row"><span className="muted small">{t.items.reduce((n, i) => n + i.quantity, 0)} item(s)</span><strong>{rupees(t.refund.amount_paise)}</strong></div>
        </button>
      ))}
    </>
  )
}
