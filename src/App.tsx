import { NavLink, Route, Routes } from 'react-router-dom'

import Admin from './routes/Admin'
import Bill from './routes/Bill'
import Card from './routes/Card'
import History from './routes/History'
import Login from './routes/Login'
import NotFound from './routes/NotFound'
import Rewards from './routes/Rewards'
import Scan from './routes/Scan'
import Setup from './routes/Setup'

/* The route table is ARCHITECTURE "Front end" verbatim. Gate 2 adds the guards; until
 * then every route is reachable, which is what makes the scaffold checkable by eye.
 *
 * The nav is a scaffold affordance, not a design decision: the member screens are "one
 * object per screen" (PRD "UI direction") and the real app navigates from the card. */
export default function App() {
  return (
    <>
      <nav aria-label="Scaffold routes">
        <NavLink to="/">Card</NavLink>
        <NavLink to="/rewards">Rewards</NavLink>
        <NavLink to="/history">History</NavLink>
        <NavLink to="/bill/demo">Bill</NavLink>
        <NavLink to="/setup">Setup</NavLink>
        <NavLink to="/login">Login</NavLink>
        <NavLink to="/scan">Scan</NavLink>
        <NavLink to="/admin">Admin</NavLink>
      </nav>
      <Routes>
        <Route path="/" element={<Card />} />
        <Route path="/bill/:id" element={<Bill />} />
        <Route path="/rewards" element={<Rewards />} />
        <Route path="/history" element={<History />} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/login" element={<Login />} />
        <Route path="/scan" element={<Scan />} />
        <Route path="/admin" element={<Admin />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </>
  )
}
