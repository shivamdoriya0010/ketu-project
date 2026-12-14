import React, { useRef, useState } from 'react'
import { api } from '../api.js'
import { REASONS, rupees } from '../format.js'
import { ErrorBox, Spinner, useLoad } from '../components/ui.jsx'
import RefundBreakdown from '../components/RefundBreakdown.jsx'
import { go } from '../nav.js'

function newKey() {
  return (crypto.randomUUID && crypto.randomUUID()) || `${Date.now()}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`
}

export default function NewReturn({ orderId }) {
  const { loading, data, error, reload } = useLoad(() => api('/me/orders'))
  const [qty, setQty] = useState({})        // line_item_id -> units to return
  const [reason, setReason] = useState('')
  const [note, setNote] = useState('')
  const [step, setStep] = useState('select') // select | review
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const busyRef = useRef(false)
  const keyRef = useRef(null)   // one Idempotency-Key per review; reused if the request is retried

  if (loading) return <Spinner />
  if (error) return <ErrorBox error={error} onRetry={reload} />
  const order = data.orders.find((o) => String(o.order_id) === String(orderId))
  if (!order) return <><ErrorBox error={{ message: 'We could not find that order.' }} /><button className="btn block" onClick={() => go('/orders')}>Back to orders</button></>

  const items = Object.entries(qty).filter(([, q]) => q > 0).map(([id, q]) => ({ line_item_id: Number(id), quantity: q }))
  const payload = { order_id: order.order_id, type: 'RETURN', reason, items, ...(note.trim() ? { note: note.trim() } : {}) }
  const canReview = items.length > 0 && reason

  const setLineQty = (l, q) => { setQty((s) => ({ ...s, [l.line_item_id]: Math.max(0, Math.min(l.returnable_quantity, q)) })); setErr(null) }

  async function guarded(fn) {
    if (busyRef.current) return          // ignore double taps
    busyRef.current = true; setBusy(true); setErr(null)
    try { await fn() } catch (e) { setErr(e) } finally { busyRef.current = false; setBusy(false) }
  }

  const review = () => guarded(async () => {
    const { refund } = await api('/me/refund-preview', { method: 'POST', body: payload })
    setPreview(refund); keyRef.current = newKey(); setStep('review'); window.scrollTo(0, 0)
  })

  const submit = () => guarded(async () => {
    const t = await api('/tickets', { method: 'POST', body: payload, headers: { 'Idempotency-Key': keyRef.current } })
    go(`/returns/${t.id}`)
  })

  const lineTitle = (id) => order.lines.find((l) => l.line_item_id === id)?.title || `Item ${id}`

  if (step === 'review') {
    return (
      <>
        <button className="link back" onClick={() => { setStep('select'); setErr(null) }}>← Edit items</button>
        <h1>Review your refund</h1>
        <p className="muted">Order {order.name} · Reason: {REASONS.find((r) => r.value === reason)?.label}</p>
        <RefundBreakdown refund={preview} titleFor={lineTitle} />
        <ErrorBox error={err} />
        <button className="btn primary block" onClick={submit} disabled={busy}>{busy ? 'Submitting…' : `Confirm return · ${rupees(preview.amount_paise)}`}</button>
        <p className="hint">You will be refunded to your original payment method after we receive and check the items. Shipping charges are not refunded.</p>
      </>
    )
  }

  return (
    <>
      <button className="link back" onClick={() => go('/orders')}>← My orders</button>
      <h1>Request a return</h1>
      <p className="muted">Order {order.name}</p>

      <h2>1. Choose items</h2>
      {order.lines.map((l) => (
        <div className={`pick ${l.eligible ? '' : 'disabled'}`} key={l.line_item_id}>
          <div>
            <div className="title">{l.title || l.sku}</div>
            <div className="muted small">{l.eligible ? `${l.returnable_quantity} of ${l.quantity} can be returned` : 'Not returnable'}</div>
          </div>
          {l.eligible && (
            <div className="stepper" role="group" aria-label={`Quantity to return for ${l.title}`}>
              <button type="button" aria-label="Decrease" onClick={() => setLineQty(l, (qty[l.line_item_id] || 0) - 1)} disabled={!(qty[l.line_item_id] > 0)}>−</button>
              <output>{qty[l.line_item_id] || 0}</output>
              <button type="button" aria-label="Increase" onClick={() => setLineQty(l, (qty[l.line_item_id] || 0) + 1)} disabled={(qty[l.line_item_id] || 0) >= l.returnable_quantity}>+</button>
            </div>
          )}
        </div>
      ))}

      <h2>2. Reason</h2>
      <div className="reasons" role="radiogroup" aria-label="Reason for return">
        {REASONS.map((r) => (
          <label key={r.value} className={`chip ${reason === r.value ? 'on' : ''}`}>
            <input type="radio" name="reason" value={r.value} checked={reason === r.value} onChange={() => setReason(r.value)} /> {r.label}
          </label>
        ))}
      </div>

      <h2>3. Anything else? <span className="muted small">(optional)</span></h2>
      <textarea rows="3" maxLength={500} placeholder="Tell us more…" value={note} onChange={(e) => setNote(e.target.value)} />

      <ErrorBox error={err} />
      <button className="btn primary block" disabled={!canReview || busy} onClick={review}>{busy ? 'Calculating…' : 'Review refund'}</button>
    </>
  )
}
