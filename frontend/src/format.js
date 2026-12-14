// Money is integer paise everywhere. Formatting uses integer maths only (no floats).
export function rupees(paise) {
  const sign = paise < 0 ? '-' : ''
  const abs = Math.abs(paise)
  const whole = Math.floor(abs / 100)
  const frac = String(abs % 100).padStart(2, '0')
  return `${sign}₹${whole.toLocaleString('en-IN')}.${frac}`
}

export function dateTime(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' })
}

export function dateOnly(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}

export const REASONS = [
  { value: 'WRONG_SIZE', label: 'Wrong size' },
  { value: 'DEFECTIVE', label: 'Defective / damaged' },
  { value: 'QUALITY_ISSUE', label: 'Quality issue' },
  { value: 'OTHER', label: 'Something else' },
]

export const INELIGIBLE_TEXT = {
  NOT_DELIVERED: 'Not delivered yet',
  OUTSIDE_RETURN_WINDOW: 'Return window closed',
  FULLY_RETURNED: 'Already requested',
}

export const STATUS = {
  LODGED: { label: 'Request received', tone: 'info', hint: 'Our support team is reviewing your request.' },
  WAREHOUSE_PENDING: { label: 'Approved – awaiting pickup & check', tone: 'info', hint: 'Approved. The items will be collected and checked at our warehouse.' },
  TO_BE_REFUNDED: { label: 'Refund being processed', tone: 'warn', hint: 'Items received. Your refund is being prepared.' },
  CLOSED: { label: 'Refunded', tone: 'ok', hint: 'Your refund has been issued to the original payment method.' },
  REJECTED: { label: 'Not approved', tone: 'bad', hint: 'We could not approve this return.' },
}
