import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes, useLocation } from "react-router-dom";
import "../shared/styles/styles.css";
import { AuthProvider, can, useAuth } from "../shared/auth/auth";
import { DashboardView } from "../shared/pages/DashboardView";
import { MfaEnrol, publicPage, useBranding } from "../shared/auth/AccountFlows";
import { AccountPage } from "../shared/pages/AccountPage";
import { OrganizationPage } from "./pages/OrganizationPage";
import { ArticlePage, HelpCenterPage } from "../shared/pages/KnowledgeBase";
import { LoginScreen, NotificationBell, Spinner } from "../shared/components/ui";
import { NewRequestPage } from "./pages/NewRequestPage";
import { RequestDetailPage } from "./pages/RequestDetailPage";
import { ReleaseNotesPage } from "./pages/ReleaseNotesPage";
import { RequestsPage } from "./pages/RequestsPage";

function Shell() {
  const { state, signOut, reload } = useAuth();
  const location = useLocation();
  const branding = useBranding();
  const pub = publicPage(location.pathname, "/portal/");
  if (pub) return pub;
  if (state.status === "loading") return <main className="auth-wrap"><Spinner /></main>;
  if (state.status === "anon") {
    return <LoginScreen title={branding?.portal_title || "Customer Portal"}
                        subtitle={branding?.portal_welcome || "Track and submit your requests."} forgotHref="/portal/forgot-password" app="portal" />;
  }
  if (state.me.kind !== "customer") {
    return (
      <main className="auth-wrap">
        <div className="card auth-card stack">
          <h1>Staff account</h1>
          <p>This portal is for customers. Use the <a href="/workspace/">staff workspace</a>.</p>
          <button className="btn" onClick={signOut}>Sign out</button>
        </div>
      </main>
    );
  }
  const me = state.me;
  if (me.mfa_required && !me.mfa_enabled) return <MfaEnrol forced onDone={reload} />;
  const orgAdmin = can(me, "user.invite");
  return (
    <>
      <header className="topbar">
        <a className="brand" href="/portal/">{branding?.portal_title || "Support Portal"}</a>
        <nav aria-label="Main">
          <NavLink to="/" end>My requests</NavLink>
          <NavLink to="/new">New request</NavLink>
          <NavLink to="/releases">What's new</NavLink>
          <NavLink to="/help">Help center</NavLink>
          {can(me, "report.read") && <NavLink to="/overview">Service overview</NavLink>}
          {orgAdmin && <NavLink to="/organization">My organization</NavLink>}
        </nav>
        <span className="spacer" />
        <NotificationBell />
        <NavLink className="small" to="/account" title="My account">{me.display_name}</NavLink>
        <button className="btn btn-sm" onClick={signOut}>Sign out</button>
      </header>
      <Routes>
        <Route path="/" element={<RequestsPage />} />
        <Route path="/new" element={<NewRequestPage />} />
        <Route path="/tickets/:key" element={<RequestDetailPage />} />
        <Route path="/releases" element={<ReleaseNotesPage />} />
        <Route path="/help" element={<HelpCenterPage />} />
        <Route path="/help/:id" element={<ArticlePage />} />
        <Route path="/overview" element={<DashboardView customer />} />
        {orgAdmin && <Route path="/organization" element={<OrganizationPage />} />}
        <Route path="/account" element={<AccountPage />} />
        <Route path="*" element={<main className="page"><p>Page not found.</p></main>} />
      </Routes>
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthProvider>
      <BrowserRouter basename="/portal">
        <Shell />
      </BrowserRouter>
    </AuthProvider>
  </StrictMode>,
);
