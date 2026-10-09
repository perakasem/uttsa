import type { ReactNode } from 'react'
import { Route, Routes } from 'react-router-dom'

import { AuthProvider } from './auth/AuthProvider'
import { Guard } from './auth/Guard'
import { decideMemberArea } from './auth/routing'
import Admin from './routes/Admin'
import Bill from './routes/Bill'
import Card from './routes/Card'
import History from './routes/History'
import Login from './routes/Login'
import NotFound from './routes/NotFound'
import Rewards from './routes/Rewards'
import Scan from './routes/Scan'
import Setup from './routes/Setup'

/* The route table is ARCHITECTURE "Front end". Guards come from src/auth/routing.ts; /scan
 * has none — partners are not auth users (CLAUDE.md hard rule 3). */
export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/" element={<MemberArea><Card /></MemberArea>} />
        <Route path="/bill/:id" element={<MemberArea><Bill /></MemberArea>} />
        <Route path="/rewards" element={<MemberArea><Rewards /></MemberArea>} />
        <Route path="/history" element={<MemberArea><History /></MemberArea>} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/login" element={<Login />} />
        <Route path="/scan" element={<Scan />} />
        <Route path="/admin/*" element={<Admin />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </AuthProvider>
  )
}

function MemberArea({ children }: { children: ReactNode }) {
  return <Guard decide={decideMemberArea}>{() => children}</Guard>
}
