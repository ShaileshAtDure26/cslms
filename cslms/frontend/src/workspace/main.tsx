import { StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import "../shared/styles.css";
import { AuthProvider, can, useAuth } from "../shared/auth";
import { LoginScreen, NotificationBell, Spinner } from "../shared/ui";
import { DashboardView } from "../shared/DashboardView";
import { MfaEnrol, publicPage, useBranding } from "../shared/account";
import { AccountPage } from "../shared/AccountPage";
import { AdminPage } from "./admin/AdminPage";
import { BacklogPage } from "./BacklogPage";
import { TimePage } from "./TimePage";
import { KnowledgePage } from "./KnowledgePage";
import { BoardPage } from "./BoardPage";
import { NewItemDialog } from "./engineering";
import { CcbPage } from "./CcbPage";
import { QaPage } from "./QaPage";
import { QueuePage } from "./QueuePage";
import { ReleasesPage } from "./ReleasesPage";
import { SearchPage } from "./SearchPage";
import { TicketPage } from "./TicketPage";

function Shell() {
  const { state, signOut, reload } = useAuth();
  const [creating, setCreating] = useState(false);
  const location = useLocation();
  const branding = useBranding();
  const product = branding?.product_name || "CSLMS";
  const pub = publicPage(location.pathname, "/workspace/");
  if (pub) return pub;
  if (state.status === "loading") return <main className="auth-wrap"><Spinner /></main>;
  if (state.status === "anon") return <LoginScreen title={`${product} Workspace`} subtitle="Staff sign-in." forgotHref="/workspace/forgot-password" app="workspace" />;
  const me = state.me;
  if (me.kind === "customer") {
    return (
      <main className="auth-wrap">
        <div className="card auth-card stack">
          <h1>Customer account</h1>
          <p>Please use the <a href="/portal/">customer portal</a>.</p>
          <button className="btn" onClick={signOut}>Sign out</button>
        </div>
      </main>
    );
  }
  if (me.mfa_required && !me.mfa_enabled) return <MfaEnrol forced onDone={reload} />;
  const triage = can(me, "ticket.triage");
  const admin = ["org.manage", "user.manage", "admin.config", "project.manage", "audit.read"].some((p) => can(me, p));
  const delivery = can(me, "ticket.read_internal");
  return (
    <>
      <header className="topbar">
        <a className="brand" href="/workspace/">{product} Workspace</a>
        <nav aria-label="Main">
          {triage && <NavLink to="/" end>Triage queue</NavLink>}
          <NavLink to="/search" end={!triage}>Search</NavLink>
          {can(me, "ticket.read_internal") && <NavLink to="/backlog">Backlog</NavLink>}
          {can(me, "ticket.read_internal") && <NavLink to="/board">Board</NavLink>}
          {can(me, "ccb.vote") && <NavLink to="/ccb">CCB</NavLink>}
          {can(me, "ticket.read_internal") && <NavLink to="/qa">QA</NavLink>}
          <NavLink to="/knowledge">Knowledge</NavLink>
          {can(me, "ticket.read_internal") && <NavLink to="/releases">Releases</NavLink>}
          {can(me, "report.read") && <NavLink to="/dashboard">Dashboard</NavLink>}
          {can(me, "ticket.read_internal") && <NavLink to="/time">Time</NavLink>}
          {admin && <NavLink to="/admin">Admin</NavLink>}
        </nav>
        <span className="spacer" />
        {(can(me, "ticket.create_internal") || can(me, "ticket.create")) &&
          <button className="btn btn-sm btn-primary" onClick={() => setCreating(true)}>+ New</button>}
        <NotificationBell />
        <NavLink className="small" to="/account" title="My account">{me.display_name}</NavLink>
        <button className="btn btn-sm" onClick={signOut}>Sign out</button>
      </header>
      <Routes>
        <Route path="/" element={triage ? <QueuePage /> : admin && !delivery ? <Navigate to="/admin" replace /> : <SearchPage />} />
        <Route path="/search" element={<SearchPage />} />
        <Route path="/backlog" element={<BacklogPage />} />
        <Route path="/time" element={<TimePage />} />
        <Route path="/board" element={<BoardPage />} />
        <Route path="/ccb" element={<CcbPage />} />
        <Route path="/qa" element={<QaPage />} />
        <Route path="/knowledge/*" element={<KnowledgePage />} />
        <Route path="/releases" element={<ReleasesPage />} />
        <Route path="/dashboard" element={<DashboardView />} />
        <Route path="/tickets/:key" element={<TicketPage />} />
        <Route path="/admin/*" element={admin ? <AdminPage /> : <main className="page"><p>Page not found.</p></main>} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="*" element={<main className="page"><p>Page not found.</p></main>} />
      </Routes>
      {creating && <NewItemDialog onClose={() => setCreating(false)} />}
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthProvider>
      <BrowserRouter basename="/workspace">
        <Shell />
      </BrowserRouter>
    </AuthProvider>
  </StrictMode>,
);
