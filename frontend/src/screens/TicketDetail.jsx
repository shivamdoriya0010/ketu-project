import React from 'react'
import { api } from '../api.js'
import { dateTime, REASONS, STATUS } from '../format.js'
import { ErrorBox, Pill, Spinner, useLoad } from '../components/ui.jsx'
import RefundBreakdown from '../components/RefundBreakdown.jsx'
import { go } from '../nav.js'

const STEPS = ['LODGED', 'WAREHOUSE_PENDING', 'TO_BE_REFUNDED', 'CLOSED']

export default function TicketDetail({ ticketId }) {
  const { loading, data, error, reload } = useLoad(async () => {
    const [ticket, orders] = await Promise.all([api(`/tickets/${ticketId}`), api('/me/orders')])
    return { ticket, orders: orders.orders }
  })
  if (loading) return <Spinner />
  if (error) return <><ErrorBox error={error} onRetry={error.status === 404 ? undefined : reload} /><button className="btn block" onClick={() => go('/returns')}>Back to my returns</button></>

  const { ticket: t, orders } = data
  const order = orders.find((o) => o.order_id === t.order_id)
  const titleFor = (id) => order?.lines.find((l) => l.line_item_id === id)?.title || `Item ${id}`
  const st = STATUS[t.status]
  const at = (s) => t.history?.find((h) => h.to === s)?.at
  const rejected = t.status === 'REJECTED'
  const reachedIdx = STEPS.indexOf(t.status)
  const rejectNote = t.history?.find((h) => h.to === 'REJECTED')?.note

  return (
    <>
      <button className="link back" onClick={() => go('/returns')}>← My returns</button>
      <div className="row"><h1>Return #{t.id}</h1><Pill tone={st.tone}>{st.label}</Pill></div>
      <p className="muted">Order {t.order_name} · {REASONS.find((r) => r.value === t.reason)?.label} · Requested {dateTime(t.created_at)}</p>

      <div className={`alert ${st.tone}`}>{st.hint}{rejected && rejectNote ? <><br /><strong>Reason:</strong> {rejectNote}</> : null}</div>

      <h2>Progress</h2>
      <ol className="timeline">
        {STEPS.map((s, i) => {
          const done = !rejected && i <= reachedIdx
          return (
            <li key={s} className={done ? 'done' : ''}>
              <span className="dot" aria-hidden="true">{done ? '✓' : ''}</span>
              <div><div>{STATUS[s].label}</div>{at(s) && <div className="muted small">{dateTime(at(s))}</div>}</div>
            </li>
          )
        })}
        {rejected && <li className="done rej"><span className="dot" aria-hidden="true">✕</span><div><div>{STATUS.REJECTED.label}</div><div className="muted small">{dateTime(at('REJECTED'))}</div></div></li>}
      </ol>

      <h2>Refund</h2>
      <RefundBreakdown refund={t.refund} titleFor={titleFor} />
      {t.refund_id && <p className="muted small">Refund reference: {t.refund_id}</p>}
      <button className="btn block" onClick={reload}>Refresh status</button>
    </>
  )
}
