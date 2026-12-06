import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  Bell,
  Calendar,
  CheckCheck,
  ChevronDown,
  KanbanSquare,
  LayoutDashboard,
  List,
  LogOut,
  Scale,
  Search,
  ShieldCheck,
  Trash2,
  User,
  X,
} from "lucide-react";
import { useAuth } from "../features/auth/AuthContext";
import {
  useDeleteNotification,
  useMarkNotificationRead,
  useNotifications,
} from "../features/notifications/hooks";
import type { NotificationRead } from "../types/api";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string; "aria-hidden"?: boolean }>;
}

const STUDENT_NAV_ITEMS: NavItem[] = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/profile", label: "Profile", icon: User },
  { to: "/scholarships", label: "Scholarships", icon: Search },
  { to: "/applications", label: "Applications", icon: KanbanSquare },
  { to: "/interviews", label: "Interviews", icon: Calendar },
  { to: "/comparison", label: "Comparison", icon: Scale },
];

const ADMIN_NAV_ITEMS: NavItem[] = [
  { to: "/admin", label: "Review queue", icon: ShieldCheck },
  { to: "/scholarships", label: "Scholarships", icon: Search },
];

export function getUserInitials(name?: string | null, email?: string | null): string {
  const source = (name || "").trim();
  if (source) {
    const parts = source.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return source.slice(0, 2).toUpperCase();
  }
  return (email || "S").charAt(0).toUpperCase();
}

export const SidebarNav: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { user, logout } = useAuth();

  if (!user) return null;

  const isAdmin = user.role === "administrator";
  const navItems = isAdmin ? ADMIN_NAV_ITEMS : STUDENT_NAV_ITEMS;
  const homePath = isAdmin ? "/admin" : "/dashboard";

  const isRouteActive = (to: string) => {
    if (to === "/dashboard") {
      return location.pathname === "/" || location.pathname === "/dashboard";
    }
    return location.pathname.startsWith(to);
  };

  const handleLogout = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <aside className="sp-sidebar" aria-label="Workspace navigation">
      <div className="sp-sidebar-top">
        <Link to={homePath} className="sp-sidebar-brand" aria-label="ScholarPal home">
          <img src="/logo-long.svg" alt="ScholarPal" className="sp-brand-logo" />
          {isAdmin && <span className="sp-drawer-console-label">Admin console</span>}
        </Link>

        <nav className="sp-sidebar-nav" aria-label="Primary destinations">
          {navItems.map(({ to, label, icon: Icon }) => {
            const active = isRouteActive(to);
            return (
              <Link
                key={to}
                to={to}
                className={`sp-sidebar-row ${active ? "is-current" : ""}`}
                aria-current={active ? "page" : undefined}
              >
                <Icon size={17} className="sp-sidebar-icon" aria-hidden={true} />
                <span>{label}</span>
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="sp-sidebar-bottom">
        <button type="button" className="sp-sidebar-logout" onClick={handleLogout}>
          <LogOut size={16} aria-hidden="true" />
          <span>Log out</span>
        </button>
      </div>
    </aside>
  );
};

export const Navbar: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user, isAuthenticated, logout } = useAuth();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [searchTerm, setSearchTerm] = useState(() => searchParams.get("q") || "");

  const hamburgerRef = useRef<HTMLButtonElement | null>(null);
  const drawerCloseRef = useRef<HTMLButtonElement | null>(null);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const notifRef = useRef<HTMLDivElement | null>(null);
  const wasDrawerOpenRef = useRef(false);

  const isAdmin = user?.role === "administrator";
  const navItems = isAdmin ? ADMIN_NAV_ITEMS : STUDENT_NAV_ITEMS;
  const homePath = isAdmin ? "/admin" : "/dashboard";
  const initials = getUserInitials(user?.full_name, user?.email);

  const {
    data: notifications = [],
    isLoading: isNotificationsLoading,
  } = useNotifications(isAuthenticated && Boolean(user) && !isAdmin);
  const markReadMutation = useMarkNotificationRead();
  const deleteNotifMutation = useDeleteNotification();

  const unreadNotifications = useMemo(
    () => notifications.filter((n) => !n.is_read),
    [notifications]
  );
  const unreadCount = unreadNotifications.length;

  useEffect(() => {
    setDrawerOpen(false);
    setAccountMenuOpen(false);
    setNotifOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    const q = searchParams.get("q");
    if (q !== null) {
      setSearchTerm(q);
    }
  }, [searchParams]);

  useEffect(() => {
    if (drawerOpen) {
      wasDrawerOpenRef.current = true;
      drawerCloseRef.current?.focus();

      const handleKeyDown = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          setDrawerOpen(false);
        }
      };
      window.addEventListener("keydown", handleKeyDown);
      return () => window.removeEventListener("keydown", handleKeyDown);
    }

    if (wasDrawerOpenRef.current) {
      wasDrawerOpenRef.current = false;
      hamburgerRef.current?.focus();
    }
  }, [drawerOpen]);

  useEffect(() => {
    if (!accountMenuOpen && !notifOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (accountMenuRef.current && !accountMenuRef.current.contains(e.target as Node)) {
        setAccountMenuOpen(false);
      }
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setAccountMenuOpen(false);
        setNotifOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [accountMenuOpen, notifOpen]);

  const handleNotificationSelect = (notif: NotificationRead) => {
    if (!notif.is_read) {
      markReadMutation.mutate({ id: notif.id, isRead: true });
    }
    setNotifOpen(false);
  };

  const handleMarkAllRead = async () => {
    await Promise.all(
      unreadNotifications.map((n) =>
        markReadMutation.mutateAsync({ id: n.id, isRead: true })
      )
    );
  };

  const handleDismissNotification = (e: React.MouseEvent, id: string) => {
    e.preventDefault();
    e.stopPropagation();
    deleteNotifMutation.mutate(id);
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = searchTerm.trim();
    navigate(trimmed ? `/scholarships?q=${encodeURIComponent(trimmed)}` : "/scholarships");
  };

  const handleLogout = async () => {
    setAccountMenuOpen(false);
    await logout();
    navigate("/login", { replace: true });
  };

  const isRouteActive = (to: string) => {
    if (to === "/dashboard") {
      return location.pathname === "/" || location.pathname === "/dashboard";
    }
    return location.pathname.startsWith(to);
  };

  return (
    <>
      <header className="workspace-header">
        <div className="workspace-header-inner">
          <div className="sp-header-left">
            {isAuthenticated ? (
              <Link to={homePath} className="workspace-wordmark" aria-label="ScholarPal home">
                <img src="/logo-long.svg" alt="ScholarPal" className="sp-brand-logo" />
              </Link>
            ) : (
              <Link to="/scholarships" className="sp-wordmark" aria-label="ScholarPal scholarships">
                <img src="/logo-long.svg" alt="ScholarPal" className="sp-brand-logo" />
              </Link>
            )}

            <form
              className="sp-header-search"
              role="search"
              onSubmit={handleSearchSubmit}
              aria-label="Search scholarships"
            >
              <Search size={16} className="sp-header-search-icon" aria-hidden="true" />
              <input
                type="search"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search scholarships or providers…"
                className="sp-header-search-input"
                aria-label="Search scholarships or providers"
              />
            </form>
          </div>

          <div className="sp-header-right">
            {isAuthenticated && user ? (
              <>
                {!isAdmin && (
                  <div className="sp-notif-wrap" ref={notifRef}>
                    <button
                      type="button"
                      className="sp-notif-btn"
                      onClick={() => {
                        setNotifOpen((prev) => !prev);
                        setAccountMenuOpen(false);
                      }}
                      aria-label={`View notifications (${unreadCount} unread)`}
                      aria-expanded={notifOpen}
                      aria-haspopup="menu"
                    >
                      <Bell size={17} aria-hidden="true" />
                      {unreadCount > 0 && (
                        <span className="sp-notif-badge" aria-hidden="true">
                          {unreadCount}
                        </span>
                      )}
                    </button>

                    {notifOpen && (
                      <div className="sp-notif-menu" role="menu" aria-label="Notifications">
                        <div className="sp-notif-header">
                          <span>Notifications ({unreadCount} unread)</span>
                          {unreadCount > 0 && (
                            <button
                              type="button"
                              onClick={handleMarkAllRead}
                              disabled={markReadMutation.isPending}
                              style={{
                                background: "none",
                                border: "none",
                                cursor: "pointer",
                                display: "inline-flex",
                                alignItems: "center",
                                gap: 4,
                                fontSize: "0.78rem",
                                fontWeight: 600,
                                color: "#0C0B08",
                                padding: 0,
                              }}
                            >
                              <CheckCheck size={13} aria-hidden="true" />
                              Mark all read
                            </button>
                          )}
                        </div>
                        {isNotificationsLoading ? (
                          <p className="sp-notif-empty">Loading notifications…</p>
                        ) : notifications.length === 0 ? (
                          <p className="sp-notif-empty">No notifications right now.</p>
                        ) : (
                          <div className="sp-notif-list">
                            {notifications.map((n) => {
                              const dest =
                                n.link && n.link.startsWith("/") ? n.link : "/dashboard";
                              return (
                                <div
                                  key={n.id}
                                  style={{
                                    display: "flex",
                                    alignItems: "flex-start",
                                    gap: "0.35rem",
                                    background: n.is_read ? "transparent" : "#FFF8E1",
                                    borderRadius: 8,
                                  }}
                                >
                                  <Link
                                    to={dest}
                                    className="sp-notif-item"
                                    role="menuitem"
                                    style={{ flex: 1 }}
                                    onClick={() => handleNotificationSelect(n)}
                                  >
                                    <span
                                      className="sp-notif-item-title"
                                      style={{ fontWeight: n.is_read ? 500 : 700 }}
                                    >
                                      {!n.is_read ? "• " : ""}
                                      {n.title}
                                    </span>
                                    <span className="sp-notif-item-desc">{n.content}</span>
                                  </Link>
                                  <button
                                    type="button"
                                    aria-label={`Dismiss notification: ${n.title}`}
                                    title="Dismiss notification"
                                    onClick={(e) => handleDismissNotification(e, n.id)}
                                    disabled={deleteNotifMutation.isPending}
                                    style={{
                                      background: "none",
                                      border: "none",
                                      cursor: "pointer",
                                      color: "#5C574E",
                                      padding: "0.55rem 0.45rem",
                                    }}
                                  >
                                    <Trash2 size={13} aria-hidden="true" />
                                  </button>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}

                <div className="sp-account-wrap" ref={accountMenuRef}>
                  <button
                    type="button"
                    className="sp-account-trigger"
                    onClick={() => setAccountMenuOpen((prev) => !prev)}
                    aria-expanded={accountMenuOpen}
                    aria-haspopup="menu"
                  >
                    <span className="sp-account-avatar" aria-hidden="true">
                      {initials}
                    </span>
                    <span className="sp-account-meta">
                      <span className="sp-account-name">{user.full_name}</span>
                      <span className="sp-account-role">
                        {isAdmin ? "Administrator" : "Student"}
                      </span>
                    </span>
                    <ChevronDown size={15} aria-hidden="true" />
                  </button>

                  {accountMenuOpen && (
                    <div className="sp-account-menu" role="menu">
                      {!isAdmin && (
                        <Link
                          to="/profile"
                          className="sp-account-menu-item"
                          role="menuitem"
                          onClick={() => setAccountMenuOpen(false)}
                        >
                          <User size={15} aria-hidden="true" />
                          <span>Profile</span>
                        </Link>
                      )}
                      <button
                        type="button"
                        className="sp-account-menu-item"
                        role="menuitem"
                        onClick={handleLogout}
                      >
                        <LogOut size={15} aria-hidden="true" />
                        <span>Log out</span>
                      </button>
                    </div>
                  )}
                </div>
              </>
            ) : (
              <nav className="sp-guest-nav" aria-label="Guest navigation">
                <Link to="/scholarships" className="sp-guest-link">
                  Scholarships
                </Link>
                <Link to="/login" className="sp-guest-link">
                  Sign in
                </Link>
                <Link to="/register" className="sp-guest-cta">
                  Create account
                </Link>
              </nav>
            )}
          </div>
        </div>
        {isAuthenticated && (
          <div className="workspace-menu-strip">
            <button
              ref={hamburgerRef}
              type="button"
              className="workspace-icon-button workspace-menu-trigger"
              onClick={() => setDrawerOpen((prev) => !prev)}
              aria-label="Open navigation menu"
              aria-expanded={drawerOpen}
              aria-controls="workspace-nav-drawer"
            >
              <List size={20} aria-hidden="true" />
            </button>
          </div>
        )}
      </header>

      {isAuthenticated && drawerOpen && (
        <div
          className="sp-drawer-backdrop"
          role="presentation"
          onClick={() => setDrawerOpen(false)}
        >
          <aside
            id="workspace-nav-drawer"
            className="sp-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Workspace navigation"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="sp-drawer-header">
              <div>
                <img src="/logo-long.svg" alt="ScholarPal" className="sp-brand-logo" />
                {isAdmin && <p className="sp-drawer-console-label">Admin console</p>}
              </div>
              <button
                ref={drawerCloseRef}
                type="button"
                className="sp-drawer-close"
                onClick={() => setDrawerOpen(false)}
                aria-label="Close navigation menu"
              >
                <X size={18} aria-hidden="true" />
              </button>
            </div>

            <nav className="sp-drawer-nav" aria-label="Primary destinations">
              {navItems.map(({ to, label, icon: Icon }) => {
                const active = isRouteActive(to);
                return (
                  <Link
                    key={to}
                    to={to}
                    className={`sp-sidebar-row ${active ? "is-current" : ""}`}
                    aria-current={active ? "page" : undefined}
                    onClick={() => setDrawerOpen(false)}
                  >
                    <Icon size={18} className="sp-sidebar-icon" aria-hidden={true} />
                    <span>{label}</span>
                  </Link>
                );
              })}
            </nav>

            <div className="sp-drawer-footer">
              <button
                type="button"
                className="sp-sidebar-logout"
                onClick={() => {
                  setDrawerOpen(false);
                  void handleLogout();
                }}
              >
                <LogOut size={16} aria-hidden="true" />
                <span>Log out</span>
              </button>
            </div>
          </aside>
        </div>
      )}
    </>
  );
};
