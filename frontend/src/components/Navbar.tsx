import { useRef, useState } from "react";
import {
  CalendarDays, ClipboardList, GraduationCap, LayoutDashboard, ListChecks,
  List, Scale, Search, UserRound, X,
} from "lucide-react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import type { UserDto } from "../api/auth";
import { useAuth } from "../features/auth/AuthContext";
import "./workspace-navigation.css";

const studentLinks = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/scholarships", label: "Scholarships", icon: Search },
  { to: "/comparison", label: "Comparison", icon: Scale },
  { to: "/applications", label: "Applications", icon: ClipboardList },
  { to: "/interviews", label: "Interviews", icon: CalendarDays },
  { to: "/profile", label: "Profile", icon: UserRound },
];
const adminLinks = [{ to: "/admin", label: "Review queue", icon: ListChecks }];

export function Navbar({ user }: { user: UserDto | null }) {
  const drawer = useRef<HTMLDialogElement>(null);
  const account = useRef<HTMLDetailsElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const navigate = useNavigate();
  const { logout } = useAuth();

  if (!user) {
    return (
      <header className="workspace-header">
        <div className="workspace-header-inner">
          <Link className="workspace-wordmark" to="/">
            <GraduationCap aria-hidden="true" /> ScholarPal
          </Link>
          <nav className="workspace-guest-links" aria-label="Public navigation">
            <NavLink to="/scholarships">Scholarships</NavLink>
            <Link to="/login">Sign in</Link>
          </nav>
        </div>
      </header>
    );
  }

  const isAdmin = user.role === "administrator";
  const home = isAdmin ? "/admin" : "/dashboard";
  const links = isAdmin ? adminLinks : studentLinks;

  return (
    <header className="workspace-header">
      <div className="workspace-header-inner">
        <div className="workspace-header-brand">
          <Link className="workspace-wordmark" to={home}>ScholarPal</Link>
        </div>

        <details
          className="workspace-account"
          ref={account}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape" && event.currentTarget.open) {
              event.currentTarget.open = false;
              event.currentTarget.querySelector("summary")?.focus();
            }
          }}
        >
          <summary className="workspace-icon-button" aria-label="Account menu">
            <UserRound aria-hidden="true" />
          </summary>
          <div className="workspace-account-panel">
            <strong>{user.full_name}</strong>
            <p>{user.email}</p>
            <button
              type="button"
              onClick={async () => {
                await logout();
                if (account.current) account.current.open = false;
                navigate("/", { replace: true });
              }}
            >
              Sign out
            </button>
          </div>
        </details>
      </div>

      <div className="workspace-menu-strip">
          <button
            type="button"
            className="workspace-icon-button workspace-menu-trigger"
            aria-label="Open navigation"
            aria-expanded={drawerOpen}
            aria-controls="workspace-navigation"
            onClick={() => {
              drawer.current?.showModal();
              setDrawerOpen(true);
            }}
          >
            <List size={20} aria-hidden="true" />
          </button>
      </div>

      <dialog
        id="workspace-navigation"
        className="workspace-drawer"
        ref={drawer}
        aria-labelledby="workspace-drawer-title"
        onClose={() => setDrawerOpen(false)}
        onClick={(event) => {
          if (event.target === event.currentTarget) event.currentTarget.close();
        }}
      >
        <div className="workspace-drawer-content">
          <div className="workspace-drawer-header">
            <div>
              <div className="workspace-wordmark" id="workspace-drawer-title">ScholarPal</div>
              {isAdmin && <p className="workspace-drawer-role">Admin console</p>}
            </div>
            <button
              type="button"
              className="workspace-icon-button"
              aria-label="Close navigation"
              onClick={() => drawer.current?.close()}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <nav aria-label={isAdmin ? "Admin navigation" : "Student navigation"}>
            {links.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} className={to === "/profile" ? "workspace-profile-link" : undefined} to={to} onClick={() => drawer.current?.close()}>
                <Icon aria-hidden="true" size={20} />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>
        </div>
      </dialog>
    </header>
  );
}
