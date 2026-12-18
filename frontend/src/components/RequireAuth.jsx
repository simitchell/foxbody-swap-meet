import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../AuthContext";

// A layout route around the pages that only make sense signed in (main.jsx).
// A signed-out visitor goes to /login?next=<this page>, and LoginForm sends
// them back after they log in (it only follows paths on this site).
//
// This is about the experience, not security: the API refuses these requests
// without a valid token, and that's what protects the data. This just sends
// people to log in instead of showing them an empty page.
//
// isAuth is read from localStorage before the first render (AuthContext), so
// a signed-in visitor who reloads the page isn't bounced to /login first.
export default function RequireAuth() {
  const { isAuth } = useAuth();
  const { pathname, search } = useLocation();

  if (!isAuth) {
    // replace swaps this page's history entry for /login instead of adding
    // one. Otherwise Back from /login would land here and redirect again,
    // trapping the visitor.
    const next = encodeURIComponent(pathname + search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  // Outlet renders whichever guarded page matched.
  return <Outlet />;
}
