import { BrowserRouter, Route, Routes } from "react-router-dom";

import { Callback } from "./auth/Callback";
import { Profile } from "./auth/Profile";
import { SessionProvider } from "./auth/SessionProvider";
import { SignIn } from "./auth/SignIn";
import { Claim } from "./pages/Claim";
import { Apply, Portal, Status } from "./pages/Placeholders";
import { RouteGuard } from "./routing/RouteGuard";

export function App() {
  return (
    <SessionProvider>
      <BrowserRouter>
        <Routes>
          {/* Public */}
          <Route path="/signin" element={<SignIn />} />
          <Route path="/auth/callback" element={<Callback />} />
          <Route path="/claim" element={<Claim />} />

          {/* Everything else routes on GET /me, and only there. */}
          <Route
            path="/*"
            element={
              <RouteGuard>
                <Routes>
                  <Route path="/apply" element={<Apply />} />
                  <Route path="/status" element={<Status />} />
                  <Route path="/portal" element={<Portal />} />
                  <Route path="/profile" element={<Profile />} />
                </Routes>
              </RouteGuard>
            }
          />
        </Routes>
      </BrowserRouter>
    </SessionProvider>
  );
}
