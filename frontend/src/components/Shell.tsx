import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";

const NAV = [
  { to: "/app", label: "Overview", end: true },
  { to: "/app/websites", label: "Websites" },
  { to: "/app/assistant", label: "AI Assistant" },
  { to: "/app/issues", label: "Issues" },
  { to: "/app/alerts", label: "Alerts" },
  { to: "/app/team", label: "Team" },
  { to: "/app/settings", label: "Settings" },
];

export default function Shell() {
  const { me, org, signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Main navigation">
        <a href="/" className="logo">SKY</a>
        <nav>
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => (isActive ? "active" : "")}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="workspace">
          <span className="muted">Workspace</span>
          <strong>{org?.name ?? "—"}</strong>
          <span className="muted">{org?.role} · Website monitoring workspace</span>
        </div>
      </aside>
      <div className="main-col">
        <header className="topbar">
          <nav className="mobile-nav" aria-label="Mobile navigation">
            {NAV.map((n) => (
              <NavLink key={n.to} to={n.to} end={n.end}>{n.label}</NavLink>
            ))}
          </nav>
          <div className="who">
            <span className="muted">{me?.user.email}</span>
            <button
              className="btn secondary small"
              onClick={() => {
                signOut();
                navigate("/login");
              }}
            >
              Sign out
            </button>
          </div>
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
