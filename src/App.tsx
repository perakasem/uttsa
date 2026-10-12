import type { ReactNode } from 'react'
import { Outlet, Route, Routes, useSearchParams } from 'react-router-dom'

import { AuthProvider } from './auth/AuthProvider'
import { Guard } from './auth/Guard'
import { decideMemberArea } from './auth/routing'
import { Grain } from './components/Grain'
import { MemberNav } from './components/MemberNav'
import { SparkleTransitionProvider } from './components/SparkleTransition'
import Admin from './routes/Admin'
import Bill from './routes/Bill'
import Card from './routes/Card'
import Join from './routes/Join'
import Profile from './routes/Profile'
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
      <SparkleTransitionProvider>
        <Routes>
          <Route element={<MemberArea><Tabs /></MemberArea>}>
            <Route path="/" element={<Card />} />
            <Route path="/rewards" element={<Rewards />} />
            <Route path="/profile" element={<Profile />} />
          </Route>
          <Route path="/bill/:id" element={<MemberArea><Bill /></MemberArea>} />
          <Route path="/setup" element={<><Grain /><Setup /></>} />
          <Route path="/login" element={<><Grain /><Login /></>} />
          <Route path="/join" element={<><Grain /><Join /></>} />
          <Route path="/scan" element={<Scan />} />
          <Route path="/admin/*" element={<Admin />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </SparkleTransitionProvider>
    </AuthProvider>
  )
}

function MemberArea({ children }: { children: ReactNode }) {
  return (
    <>
      <Grain />
      <Guard decide={decideMemberArea}>{() => children}</Guard>
    </>
  )
}

/* The three tabs share one MemberNav, outside the screens, so switching tabs keeps the bar
 * and slides its thumb instead of swapping one bar for another. Hidden on the self-report
 * picker (/?redeem), which is a step with its own Cancel, not a tab. */
function Tabs() {
  const [params] = useSearchParams()
  return (
    <>
      <Outlet />
      {!params.has('redeem') && <MemberNav />}
    </>
  )
}
