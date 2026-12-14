import React, { useCallback, useEffect, useState } from 'react'
import { session, setUnauthorizedHandler } from './api.js'
import { go } from './nav.js'
import Login from './screens/Login.jsx'
import Orders from './screens/Orders.jsx'
import NewReturn from './screens/NewReturn.jsx'
import Returns from './screens/Returns.jsx'
import TicketDetail from './screens/TicketDetail.jsx'

// Tiny hash router: #/orders, #/return/<orderId>, #/returns, #/returns/<ticketId>
function useRoute() {
  const read = () => (window.location.hash || '#/orders').replace(/^#/, '')
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const on = () => setRoute(read())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return route
}


export default function App() {
  const [authed, setAuthed] = useState(!!session.get())
  const route = useRoute()

  const logout = useCallback(() => { session.clear(); setAuthed(false); go('/orders') }, [])
  useEffect(() => { setUnauthorizedHandler(logout) }, [logout])

  if (!authed) return <Login onLoggedIn={() => setAuthed(true)} />

  const parts = route.split('/').filter(Boolean)
  let screen
  if (parts[0] === 'return' && parts[1]) screen = <NewReturn key={parts[1]} orderId={parts[1]} />
  else if (parts[0] === 'returns' && parts[1]) screen = <TicketDetail key={parts[1]} ticketId={parts[1]} />
  else if (parts[0] === 'returns') screen = <Returns />
  else screen = <Orders />

  const tab = parts[0] === 'returns' ? 'returns' : 'orders'
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark">K</span> KOTU Returns</div>
        <button className="link" onClick={logout}>Log out</button>
      </header>
      <main className="content">{screen}</main>
      <nav className="tabbar" aria-label="Main">
        <a href="#/orders" className={tab === 'orders' ? 'on' : ''}>My orders</a>
        <a href="#/returns" className={tab === 'returns' ? 'on' : ''}>My returns</a>
      </nav>
    </div>
  )
}
