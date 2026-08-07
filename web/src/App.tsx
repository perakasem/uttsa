import { BrowserRouter, Route, Routes } from "react-router-dom";

import { Callback } from "./auth/Callback";
import { Profile } from "./auth/Profile";
import { SessionProvider } from "./auth/SessionProvider";
import { SignIn } from "./auth/SignIn";
import { Apply } from "./pages/Apply";
import { Checkout } from "./pages/Checkout";
import { Claim } from "./pages/Claim";
import { EventDetailPage, Events } from "./pages/Events";
import { Portal } from "./pages/Portal";
import { Status } from "./pages/Status";
import { ApplicationQueue } from "./pages/exec/ApplicationQueue";
import { DiscountCodes } from "./pages/exec/DiscountCodes";
import { EventEditor } from "./pages/exec/EventEditor";
import { FinanceQueue } from "./pages/exec/FinanceQueue";
import { EventList } from "./pages/exec/EventList";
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
                  {/* Portal owns its own sub-routes (card, points), so it needs the
                      wildcard — the guard already permits prefixes of a destination. */}
                  <Route path="/portal/*" element={<Portal />} />
                  <Route path="/events" element={<Events />} />
                  <Route path="/events/:eventId" element={<EventDetailPage />} />
                  <Route path="/events/:eventId/checkout" element={<Checkout />} />
                  <Route path="/exec/applications" element={<ApplicationQueue />} />
                  <Route path="/exec/events" element={<EventList />} />
                  <Route path="/exec/events/:eventId" element={<EventEditor />} />
                  <Route path="/exec/discount-codes" element={<DiscountCodes />} />
                  <Route path="/exec/finance" element={<FinanceQueue />} />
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
