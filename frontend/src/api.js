// Thin fetch wrapper: JSON in/out, bearer token, and normalised errors ({status, code, message}).
const TOKEN_KEY = 'kotu_returns_token'

export const session = {
  get() { try { return sessionStorage.getItem(TOKEN_KEY) } catch { return null } },
  set(t) { try { sessionStorage.setItem(TOKEN_KEY, t) } catch { /* private mode: token lives in memory only */ } },
  clear() { try { sessionStorage.removeItem(TOKEN_KEY) } catch { /* ignore */ } },
}

let onUnauthorized = () => {}
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn }

const FRIENDLY = {
  INVALID_PHONE: 'Please enter a valid 10-digit Indian mobile number.',
  INVALID_OTP: 'That OTP is not correct. Please check and try again.',
  UNAUTHENTICATED: 'Your session has expired. Please log in again.',
  ORDER_NOT_FOUND: 'We could not find that order.',
  NOT_DELIVERED: 'This order has not been delivered yet, so it cannot be returned.',
  OUTSIDE_RETURN_WINDOW: 'The 15-day return window for this order has passed.',
  QUANTITY_EXCEEDS_RETURNABLE: 'You have asked to return more units than are still returnable.',
  VALIDATION_ERROR: 'Something in the request was not valid. Please review and try again.',
  TICKET_NOT_FOUND: 'We could not find that return request.',
}

export async function api(path, { method = 'GET', body, headers = {}, auth = true } = {}) {
  const h = { Accept: 'application/json', ...headers }
  if (body !== undefined) h['Content-Type'] = 'application/json'
  const token = session.get()
  if (auth && token) h.Authorization = `Bearer ${token}`
  let res
  try {
    res = await fetch(`/api${path}`, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch {
    throw { status: 0, code: 'NETWORK', message: 'Could not reach the server. Check your connection and try again.' }
  }
  let data = null
  try { data = await res.json() } catch { /* empty or non-JSON body */ }
  if (!res.ok) {
    const code = data?.error?.code || 'ERROR'
    if (res.status === 401 && auth && code === 'UNAUTHENTICATED') onUnauthorized()
    throw { status: res.status, code, message: FRIENDLY[code] || data?.error?.message || 'Something went wrong. Please try again.' }
  }
  return data
}
