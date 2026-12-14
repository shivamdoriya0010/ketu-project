import React, { useEffect, useRef, useState } from 'react'
import { api, session } from '../api.js'
import { ErrorBox } from '../components/ui.jsx'

export default function Login({ onLoggedIn }) {
  const [step, setStep] = useState('phone') // phone | otp
  const [phone, setPhone] = useState('')
  const [otp, setOtp] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [cooldown, setCooldown] = useState(0)
  const busyRef = useRef(false) // blocks double taps synchronously (state updates are async)

  useEffect(() => {
    if (cooldown <= 0) return
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000)
    return () => clearTimeout(t)
  }, [cooldown])

  async function guarded(fn) {
    if (busyRef.current) return
    busyRef.current = true; setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e) } finally { busyRef.current = false; setBusy(false) }
  }

  const sendOtp = (e) => { e?.preventDefault(); return guarded(async () => {
    await api('/auth/otp/request', { method: 'POST', body: { phone }, auth: false })
    setStep('otp'); setOtp(''); setCooldown(30)
  }) }

  const verify = (e) => { e.preventDefault(); return guarded(async () => {
    const { token } = await api('/auth/otp/verify', { method: 'POST', body: { phone, otp }, auth: false })
    session.set(token); onLoggedIn()
  }) }

  return (
    <div className="login">
      <div className="login-card">
        <div className="brand big"><span className="brand-mark">K</span> KOTU Returns</div>
        <p className="muted">Return items from your delivered KOTU orders and track your refund.</p>

        {step === 'phone' ? (
          <form onSubmit={sendOtp} noValidate>
            <label htmlFor="phone">Mobile number</label>
            <div className="phone-row">
              <span className="prefix">+91</span>
              <input id="phone" type="tel" inputMode="numeric" autoComplete="tel-national" placeholder="98765 43210"
                value={phone} onChange={(e) => setPhone(e.target.value)} autoFocus />
            </div>
            <ErrorBox error={error} />
            <button className="btn primary block" disabled={busy || phone.replace(/\D/g, '').length < 10}>
              {busy ? 'Sending…' : 'Send OTP'}
            </button>
            <p className="hint">Use the mobile number you gave KOTU when ordering.</p>
          </form>
        ) : (
          <form onSubmit={verify} noValidate>
            <p>We sent a 6-digit OTP to <strong>{phone}</strong>. <button type="button" className="link" onClick={() => { setStep('phone'); setError(null) }}>Change</button></p>
            <label htmlFor="otp">Enter OTP</label>
            <input id="otp" className="otp" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
              value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))} autoFocus />
            <ErrorBox error={error} />
            <button className="btn primary block" disabled={busy || otp.length !== 6}>{busy ? 'Verifying…' : 'Verify & continue'}</button>
            <button type="button" className="btn ghost block" disabled={busy || cooldown > 0} onClick={sendOtp}>
              {cooldown > 0 ? `Resend OTP in ${cooldown}s` : 'Resend OTP'}
            </button>
          </form>
        )}
      </div>
    </div>
  )
}
