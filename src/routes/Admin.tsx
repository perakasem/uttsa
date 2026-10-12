import { Navigate, Route, Routes } from 'react-router-dom'

import { Guard } from '../auth/Guard'
import { decideAdmin } from '../auth/routing'
import { AdminLayout } from './admin/AdminLayout'
import AdminLog from './admin/AdminLog'
import AdminMembers from './admin/AdminMembers'
import AdminOverview from './admin/AdminOverview'
import AdminPartners from './admin/AdminPartners'
import AdminRequests from './admin/AdminRequests'
import { AdminSignIn } from './admin/AdminSignIn'

/* `/admin`: Google sign-in plus a row in `admins` (ARCHITECTURE "Auth"). Desktop-first,
 * usable at phone width. Overview is the landing section. */
export default function Admin() {
  return (
    <Guard decide={decideAdmin}>
      {(view) =>
        view === 'app' ? (
          <AdminLayout>
            <Routes>
              <Route index element={<AdminOverview />} />
              <Route path="members" element={<AdminMembers />} />
              <Route path="requests" element={<AdminRequests />} />
              <Route path="partners" element={<AdminPartners />} />
              {/* Scanner links moved into each partner's panel; old bookmarks land there. */}
              <Route path="links" element={<Navigate to="/admin/partners" replace />} />
              <Route path="log" element={<AdminLog />} />
              <Route path="*" element={<Navigate to="/admin" replace />} />
            </Routes>
          </AdminLayout>
        ) : (
          <AdminSignIn denied={view === 'denied'} />
        )
      }
    </Guard>
  )
}
