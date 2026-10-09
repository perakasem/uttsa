import { Navigate, Route, Routes } from 'react-router-dom'

import { Guard } from '../auth/Guard'
import { decideAdmin } from '../auth/routing'
import { AdminLayout } from './admin/AdminLayout'
import AdminLinks from './admin/AdminLinks'
import AdminMembers from './admin/AdminMembers'
import AdminPartners from './admin/AdminPartners'
import { AdminSignIn } from './admin/AdminSignIn'

/* `/admin`: Google sign-in plus a row in `admins` (ARCHITECTURE "Auth"). Desktop-first,
 * usable at phone width. Overview (gate 6) will become the index; until then it is
 * Members. */
export default function Admin() {
  return (
    <Guard decide={decideAdmin}>
      {(view) =>
        view === 'app' ? (
          <AdminLayout>
            <Routes>
              <Route index element={<Navigate to="members" replace />} />
              <Route path="members" element={<AdminMembers />} />
              <Route path="partners" element={<AdminPartners />} />
              <Route path="links" element={<AdminLinks />} />
              <Route path="*" element={<Navigate to="members" replace />} />
            </Routes>
          </AdminLayout>
        ) : (
          <AdminSignIn denied={view === 'denied'} />
        )
      }
    </Guard>
  )
}
