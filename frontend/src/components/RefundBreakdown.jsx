import React from 'react'
import { rupees } from '../format.js'

// Shows the refund the API calculated, with its GST breakdown per line. Nothing is computed here.
export default function RefundBreakdown({ refund, titleFor }) {
  return (
    <div className="card">
      {refund.lines.map((l) => (
        <div className="refund-line" key={l.line_item_id}>
          <div className="row">
            <strong>{titleFor(l.line_item_id)} × {l.quantity}</strong>
            <strong>{rupees(l.amount_paise)}</strong>
          </div>
          <dl className="gst">
            <div><dt>Taxable value</dt><dd>{rupees(l.taxable_paise)}</dd></div>
            {l.igst_paise > 0
              ? <div><dt>IGST @ {l.gst_rate}%</dt><dd>{rupees(l.igst_paise)}</dd></div>
              : <>
                  <div><dt>CGST @ {l.gst_rate / 2}%</dt><dd>{rupees(l.cgst_paise)}</dd></div>
                  <div><dt>SGST @ {l.gst_rate / 2}%</dt><dd>{rupees(l.sgst_paise)}</dd></div>
                </>}
          </dl>
        </div>
      ))}
      <div className="row total"><span>Total refund</span><strong>{rupees(refund.amount_paise)}</strong></div>
    </div>
  )
}
