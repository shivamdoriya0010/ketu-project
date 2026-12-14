import React from 'react'

export function Spinner({ label = 'Loading…' }) {
  return <div className="center muted" role="status"><span className="spinner" aria-hidden="true" /> {label}</div>
}

export function ErrorBox({ error, onRetry }) {
  if (!error) return null
  return (
    <div className="alert bad" role="alert">
      <div>{error.message || 'Something went wrong.'}</div>
      {onRetry && <button className="btn small" onClick={onRetry}>Try again</button>}
    </div>
  )
}

export function Pill({ tone = 'info', children }) {
  return <span className={`pill ${tone}`}>{children}</span>
}

// Loads data on mount with loading/error/retry handling.
export function useLoad(fn, deps = []) {
  const [state, setState] = React.useState({ loading: true, data: null, error: null })
  const run = React.useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }))
    try { setState({ loading: false, data: await fn(), error: null }) }
    catch (error) { setState({ loading: false, data: null, error }) }
  }, deps) // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { run() }, [run])
  return { ...state, reload: run }
}
