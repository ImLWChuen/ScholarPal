import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  Bell,
  BookmarkCheck,
  CheckCircle2,
  ChevronUp,
  FileText,
  Flag,
  FolderKanban,
  GraduationCap,
  LayoutGrid,
  List,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  ShieldCheck,
  User,
  Video,
  X,
} from "lucide-react";
import { useApplications } from "../features/applications/hooks";
import { useInterviews } from "../features/applications/interviewHooks";
import { useAuth } from "../features/auth/AuthContext";
import {
  useMarkNotificationRead,
  useNotifications,
} from "../features/notifications/hooks";
import { useMyProfile, usePublishedScholarships } from "../features/profile/hooks";
import {
  hasUnsyncedSupplementaryProfile,
  loadSupplementaryProfile,
  normalizeSupplementaryProfile,
  saveSupplementaryProfile,
  subscribeProfileMediaChanges,
} from "../utils/profileMedia";

interface NavItem {
  id: string;
  to: string;
  label: string;
  icon: React.ComponentType<{ size?: number; className?: string; "aria-hidden"?: boolean }>;
}

const STUDENT_NAV_ITEMS: NavItem[] = [
  { id: "home", to: "/dashboard", label: "Home", icon: LayoutGrid },
  { id: "documents", to: "/applications#checklists", label: "Documents", icon: FileText },
  { id: "shortlist", to: "/comparison", label: "Compare", icon: BookmarkCheck },
  { id: "applications", to: "/applications", label: "Applications", icon: FolderKanban },
  { id: "meet", to: "/interviews", label: "Interviews", icon: Video },
  { id: "scholarships", to: "/scholarships", label: "Scholarships", icon: GraduationCap },
  { id: "eligibility", to: "/eligibility", label: "Eligibility", icon: CheckCircle2 },
  { id: "report", to: "/report", label: "Report", icon: Flag },
];

const ADMIN_NAV_ITEMS: NavItem[] = [
  { id: "admin", to: "/admin", label: "Review Queue", icon: ShieldCheck },
  { id: "scholarships", to: "/scholarships", label: "Scholarships", icon: GraduationCap },
  { id: "report", to: "/report", label: "Report", icon: Flag },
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

function checkNavActive(item: NavItem, pathname: string, hash: string): boolean {
  if (item.id === "home") {
    return pathname === "/" || pathname === "/dashboard";
  }
  if (item.id === "documents") {
    return pathname === "/applications" && hash === "#checklists";
  }
  if (item.id === "applications") {
    return pathname.startsWith("/applications") && hash !== "#checklists";
  }
  const basePath = item.to.split("#")[0];
  return pathname.startsWith(basePath);
}

const SIDEBAR_STORAGE_KEY = "sp_liquid_sidebar_collapsed";

export const SidebarNav: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { user, logout } = useAuth();

  const [collapsed, setCollapsed] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    try {
      return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const { data: sidebarProfile } = useMyProfile(Boolean(user) && user?.role !== "administrator");
  const [cachedExtras, setCachedExtras] = useState(() =>
    loadSupplementaryProfile(user?.id)
  );
  const accountMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const sync = () => setCachedExtras(loadSupplementaryProfile(user?.id));
    sync();
    return subscribeProfileMediaChanges(sync);
  }, [user?.id]);

  const profileExtras = useMemo(() => {
    if (
      sidebarProfile &&
      user?.id &&
      sidebarProfile.user_id === user.id &&
      !hasUnsyncedSupplementaryProfile(user.id) &&
      sidebarProfile.supplementary_data &&
      typeof sidebarProfile.supplementary_data === "object" &&
      Object.keys(sidebarProfile.supplementary_data as Record<string, unknown>).length > 0
    ) {
      return normalizeSupplementaryProfile(sidebarProfile.supplementary_data);
    }
    return cachedExtras;
  }, [sidebarProfile, user?.id, cachedExtras]);

  useEffect(() => {
    setAccountMenuOpen(false);
  }, [location.pathname, location.hash]);

  useEffect(() => {
    if (!accountMenuOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (accountMenuRef.current && !accountMenuRef.current.contains(e.target as Node)) {
        setAccountMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setAccountMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [accountMenuOpen]);

  if (!user) return null;

  const isAdmin = user.role === "administrator";
  const navItems = isAdmin ? ADMIN_NAV_ITEMS : STUDENT_NAV_ITEMS;
  const homePath = isAdmin ? "/admin" : "/dashboard";
  const effectiveName = profileExtras.displayNameOverride.trim() || user.full_name;
  const effectiveEmail = profileExtras.emailOverride.trim() || user.email;
  const avatarUrl = profileExtras.avatarDataUrl;
  const initials = getUserInitials(effectiveName, effectiveEmail);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      if (typeof window !== "undefined") {
        try {
          window.localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? "1" : "0");
        } catch {
          // Ignore storage write errors
        }
      }
      return next;
    });
  };

  const handleLogout = async () => {
    setAccountMenuOpen(false);
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <aside
      className={`lg-sidebar ${collapsed ? "is-collapsed" : ""}`}
      aria-label="Workspace navigation"
    >
      <div className="lg-sidebar-top">
        <div className="lg-sidebar-brand-row">
          <Link to={homePath} className="lg-sidebar-brand-link" aria-label="ScholarPal home">
            {collapsed ? (
              <img
                src="/logo-square.svg"
                alt="ScholarPal"
                className="lg-sidebar-logo-square"
              />
            ) : (
              <img
                src="/logo-long.svg"
                alt="ScholarPal"
                className="lg-sidebar-logo-long"
              />
            )}
          </Link>

          <button
            type="button"
            className="lg-collapse-btn"
            onClick={toggleCollapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen size={16} aria-hidden="true" />
            ) : (
              <PanelLeftClose size={16} aria-hidden="true" />
            )}
          </button>
        </div>

        <nav className="lg-sidebar-nav" aria-label="Primary destinations">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = checkNavActive(item, location.pathname, location.hash);
            return (
              <Link
                key={item.id}
                to={item.to}
                className={`lg-nav-item ${active ? "is-active" : ""}`}
                aria-current={active ? "page" : undefined}
                title={collapsed ? item.label : undefined}
              >
                <Icon size={18} className="lg-nav-icon" aria-hidden={true} />
                {!collapsed && <span>{item.label}</span>}
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="lg-sidebar-bottom">
        <div className="lg-sidebar-account-wrap" ref={accountMenuRef}>
          <button
            type="button"
            className="lg-sidebar-profile-btn"
            onClick={() => setAccountMenuOpen((prev) => !prev)}
            aria-expanded={accountMenuOpen}
            aria-haspopup="menu"
            title={collapsed ? `${effectiveName} (Account)` : undefined}
          >
            <span className="lg-profile-avatar" aria-hidden="true">
              {avatarUrl ? (
                <img src={avatarUrl} alt="" className="lg-profile-avatar-img" />
              ) : (
                initials
              )}
            </span>
            {!collapsed && (
              <>
                <span className="lg-profile-meta">
                  <span className="lg-profile-name">{effectiveName}</span>
                  <span className="lg-profile-role">
                    {isAdmin ? "Administrator" : "Student"}
                  </span>
                </span>
                <ChevronUp size={15} className="lg-profile-chevron" aria-hidden="true" />
              </>
            )}
          </button>

          {accountMenuOpen && (
            <div className="lg-sidebar-account-menu sp-menu-origin" data-origin="bottom-left" role="menu">
              <div className="lg-account-menu-header">
                <strong>{effectiveName}</strong>
                <span>{effectiveEmail}</span>
              </div>
              {!isAdmin && (
                <Link
                  to="/profile"
                  className="lg-menu-item"
                  role="menuitem"
                  onClick={() => setAccountMenuOpen(false)}
                >
                  <User size={15} aria-hidden="true" />
                  <span>Profile</span>
                </Link>
              )}
              <button
                type="button"
                className="lg-menu-item lg-menu-item-danger"
                role="menuitem"
                onClick={handleLogout}
              >
                <LogOut size={15} aria-hidden="true" />
                <span>Log Out</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
};

export const Navbar: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user, isAuthenticated, logout } = useAuth();
  const isAdmin = user?.role === "administrator";
  const studentEnabled = isAuthenticated && !isAdmin;
  const { data: apiNotifications = [] } = useNotifications(studentEnabled);
  const markNotificationRead = useMarkNotificationRead();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerAccountOpen, setDrawerAccountOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [searchTerm, setSearchTerm] = useState(() => searchParams.get("q") || "");
  const [searchExpanded, setSearchExpanded] = useState(() => Boolean(searchParams.get("q")));
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const skipNextSearchSyncRef = useRef(false);
  const [drawerExtras, setDrawerExtras] = useState(() => loadSupplementaryProfile(user?.id));

  const hamburgerRef = useRef<HTMLButtonElement | null>(null);
  const drawerCloseRef = useRef<HTMLButtonElement | null>(null);
  const notifRef = useRef<HTMLDivElement | null>(null);
  const wasDrawerOpenRef = useRef(false);

  const { data: liveApplications = [] } = useApplications(studentEnabled);
  const { data: liveInterviews = [] } = useInterviews(studentEnabled);
  const { data: publishedScholarships = [] } = usePublishedScholarships(studentEnabled);
  const { data: myProfile } = useMyProfile(studentEnabled);
  const navItems = isAdmin ? ADMIN_NAV_ITEMS : STUDENT_NAV_ITEMS;
  const effectiveName = drawerExtras.displayNameOverride.trim() || user?.full_name || "ScholarPal User";
  const drawerAvatarUrl = drawerExtras.avatarDataUrl;
  const initials = getUserInitials(effectiveName, drawerExtras.emailOverride.trim() || user?.email);

  useEffect(() => {
    if (!myProfile || !user?.id || myProfile.user_id !== user.id) {
      return;
    }
    if (hasUnsyncedSupplementaryProfile(user.id)) {
      return;
    }
    const rawServer = myProfile.supplementary_data;
    if (
      rawServer &&
      typeof rawServer === "object" &&
      Object.keys(rawServer as Record<string, unknown>).length > 0
    ) {
      const normalized = normalizeSupplementaryProfile(rawServer);
      const current = loadSupplementaryProfile(user.id);
      if (JSON.stringify(normalized) !== JSON.stringify(current)) {
        saveSupplementaryProfile(user.id, normalized);
      }
    }
  }, [myProfile, user?.id]);

  useEffect(() => {
    const sync = () => setDrawerExtras(loadSupplementaryProfile(user?.id));
    sync();
    return subscribeProfileMediaChanges(sync);
  }, [user?.id]);

  useEffect(() => {
    setDrawerOpen(false);
    setDrawerAccountOpen(false);
    setNotifOpen(false);
  }, [location.pathname, location.hash]);

  useEffect(() => {
    if (skipNextSearchSyncRef.current) {
      skipNextSearchSyncRef.current = false;
      return;
    }
    const q = searchParams.get("q");
    if (location.pathname === "/scholarships") {
      setSearchTerm(q ?? "");
    } else if (q !== null) {
      setSearchTerm(q);
    }
  }, [searchParams, location.pathname]);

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
    if (!notifOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setNotifOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [notifOpen]);

  const notifications = React.useMemo(() => {
    if (!isAuthenticated || isAdmin) return [];
    const items: { id: string; apiId?: string; title: string; desc: string; to: string }[] = [];

    for (const n of apiNotifications) {
      if (!n.is_read) {
        items.push({
          id: `api-${n.id}`,
          apiId: n.id,
          title: n.title,
          desc: n.content,
          to: n.link && n.link.startsWith("/") ? n.link : "/dashboard",
        });
      }
    }

    const activeInterviews = liveInterviews.filter((item) => {
      const status = (item.status ?? "scheduled").toLowerCase();
      return status !== "cancelled" && status !== "completed";
    });
    for (let i = 0; i < activeInterviews.length; i += 1) {
      for (let j = i + 1; j < activeInterviews.length; j += 1) {
        const a = activeInterviews[i];
        const b = activeInterviews[j];
        const sA = Date.parse(a.scheduled_at);
        const sB = Date.parse(b.scheduled_at);
        if (!Number.isNaN(sA) && !Number.isNaN(sB)) {
          const eA = sA + (a.duration_minutes ?? 60) * 60000;
          const eB = sB + (b.duration_minutes ?? 60) * 60000;
          if (sA < eB && sB < eA) {
            items.push({
              id: `conflict-${a.id}-${b.id}`,
              title: "Interview scheduling overlap",
              desc: `${a.scholarship_title ?? "Interview"} overlaps with ${b.scholarship_title ?? "Interview"}`,
              to: "/interviews",
            });
          }
        }
      }
    }

    const nowMs = Date.now();
    for (const sch of publishedScholarships) {
      if (!sch.deadline) continue;
      const ms = Date.parse(sch.deadline);
      if (!Number.isNaN(ms) && ms >= nowMs && ms - nowMs <= 14 * 86400000) {
        items.push({
          id: `deadline-${sch.id}`,
          title: "Approaching deadline",
          desc: `${sch.title} (${sch.provider})`,
          to: `/scholarships/${sch.id}`,
        });
      }
    }

    for (const app of liveApplications) {
      if (app.stage === "Withdrawn") continue;
      const ready = app.readiness?.ready_count ?? 0;
      const total = app.readiness?.total_required ?? 0;
      if (total > 0 && ready < total) {
        items.push({
          id: `app-${app.id}`,
          title: "Checklist incomplete",
          desc: `${ready} of ${total} documents ready`,
          to: "/applications",
        });
        break;
      }
    }

    return items;
  }, [isAuthenticated, isAdmin, apiNotifications, liveInterviews, publishedScholarships, liveApplications]);

  const buildScholarshipsSearchUrl = (rawQuery: string) => {
    const nextParams =
      location.pathname === "/scholarships"
        ? new URLSearchParams(searchParams)
        : new URLSearchParams();
    const trimmed = rawQuery.trim();
    if (trimmed) {
      nextParams.set("q", trimmed);
    } else {
      nextParams.delete("q");
    }
    const qs = nextParams.toString();
    return qs ? `/scholarships?${qs}` : "/scholarships";
  };

  const handleSearchChange = (nextValue: string) => {
    setSearchTerm(nextValue);
    if (location.pathname === "/scholarships") {
      const nextUrl = buildScholarshipsSearchUrl(nextValue);
      const currentUrl = location.search ? `${location.pathname}${location.search}` : location.pathname;
      if (nextUrl !== currentUrl) {
        skipNextSearchSyncRef.current = true;
        navigate(nextUrl, { replace: true });
      }
    }
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    navigate(buildScholarshipsSearchUrl(searchTerm));
  };

  const handleLogout = async () => {
    setDrawerAccountOpen(false);
    setDrawerOpen(false);
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <>
      <header className="lg-topbar">
        <div className="lg-topbar-left">
          {isAuthenticated ? (
            <button
              ref={hamburgerRef}
              type="button"
              className="lg-mobile-menu-btn"
              onClick={() => setDrawerOpen((prev) => !prev)}
              aria-label="Open navigation menu"
              aria-expanded={drawerOpen}
              aria-controls="workspace-nav-drawer"
            >
              <List size={20} aria-hidden="true" />
            </button>
          ) : (
            <Link to="/scholarships" className="lg-sidebar-brand-link" aria-label="ScholarPal scholarships">
              <img
                src="/logo-long.svg"
                alt="ScholarPal"
                className="lg-sidebar-logo-long"
              />
            </Link>
          )}

          <form
            className={`lg-search-form sp-search-expand ${searchExpanded || searchTerm ? "is-expanded" : ""}`}
            role="search"
            onSubmit={handleSearchSubmit}
            aria-label="Search scholarships"
          >
            <button
              type="button"
              tabIndex={-1}
              className="sp-search-trigger-btn"
              aria-label="Focus scholarship search"
              onClick={() => {
                setSearchExpanded(true);
                searchInputRef.current?.focus();
              }}
            >
              <Search size={16} className="lg-search-icon" aria-hidden="true" />
            </button>
            <input
              ref={searchInputRef}
              type="search"
              value={searchTerm}
              onFocus={() => setSearchExpanded(true)}
              onBlur={() => {
                if (!searchTerm.trim()) setSearchExpanded(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  if (searchTerm) {
                    handleSearchChange("");
                  } else {
                    setSearchExpanded(false);
                    searchInputRef.current?.blur();
                  }
                }
              }}
              onChange={(e) => handleSearchChange(e.target.value)}
              placeholder="Search..."
              className="lg-search-input"
              aria-label="Search scholarships or providers"
            />
            {searchTerm && (
              <button
                type="button"
                className="sp-search-clear-btn"
                aria-label="Clear search"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => {
                  handleSearchChange("");
                  searchInputRef.current?.focus();
                }}
              >
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </form>
        </div>

        <div className="lg-topbar-right">
          {isAuthenticated && user ? (
            !isAdmin ? (
              <div className="sp-notif-wrap" ref={notifRef}>
                <button
                  type="button"
                  className="lg-icon-orb"
                  onClick={() => setNotifOpen((prev) => !prev)}
                  aria-label={`View notifications (${notifications.length})`}
                  aria-expanded={notifOpen}
                  aria-haspopup="menu"
                >
                  <Bell size={17} aria-hidden="true" />
                  {notifications.length > 0 && (
                    <span className="lg-orb-badge" aria-hidden="true">
                      {notifications.length}
                    </span>
                  )}
                </button>

                {notifOpen && (
                  <div
                    className="lg-dropdown-glass sp-menu-origin"
                    data-origin="top-right"
                    role="menu"
                    aria-label="Notifications"
                  >
                    <div className="sp-notif-header">
                      <span>Notifications</span>
                      <span>{notifications.length}</span>
                    </div>
                    {notifications.length === 0 ? (
                      <p className="sp-notif-empty">No new notifications right now.</p>
                    ) : (
                      <div className="sp-notif-list">
                        {notifications.map((n) => (
                          <Link
                            key={n.id}
                            to={n.to}
                            className="sp-notif-item"
                            role="menuitem"
                            onClick={() => {
                              if (n.apiId) {
                                markNotificationRead.mutate({ id: n.apiId, isRead: true });
                              }
                              setNotifOpen(false);
                            }}
                          >
                            <span className="sp-notif-item-title">{n.title}</span>
                            <span className="sp-notif-item-desc">{n.desc}</span>
                          </Link>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <Link to="/admin" className="lg-stage-chip">
                <ShieldCheck size={14} aria-hidden="true" />
                <span>Admin Console</span>
              </Link>
            )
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
      </header>

      {isAuthenticated && user && drawerOpen && (
        <div
          className="lg-drawer-backdrop"
          role="presentation"
          onClick={() => setDrawerOpen(false)}
        >
          <aside
            id="workspace-nav-drawer"
            className="lg-mobile-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Workspace navigation"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="lg-sidebar-top">
              <div className="lg-sidebar-brand-row">
                <img
                  src="/logo-long.svg"
                  alt="ScholarPal"
                  className="lg-sidebar-logo-long"
                />
                <button
                  ref={drawerCloseRef}
                  type="button"
                  className="lg-collapse-btn"
                  onClick={() => setDrawerOpen(false)}
                  aria-label="Close navigation menu"
                >
                  <X size={16} aria-hidden="true" />
                </button>
              </div>

              <nav className="lg-sidebar-nav" aria-label="Primary destinations">
                {navItems.map((item) => {
                  const Icon = item.icon;
                  const active = checkNavActive(item, location.pathname, location.hash);
                  return (
                    <Link
                      key={item.id}
                      to={item.to}
                      className={`lg-nav-item ${active ? "is-active" : ""}`}
                      aria-current={active ? "page" : undefined}
                      onClick={() => setDrawerOpen(false)}
                    >
                      <Icon size={18} className="lg-nav-icon" aria-hidden={true} />
                      <span>{item.label}</span>
                    </Link>
                  );
                })}
              </nav>
            </div>

            <div className="lg-sidebar-bottom">
              <div className="lg-sidebar-account-wrap">
                <button
                  type="button"
                  className="lg-sidebar-profile-btn"
                  onClick={() => setDrawerAccountOpen((prev) => !prev)}
                  aria-expanded={drawerAccountOpen}
                  aria-haspopup="menu"
                >
                  <span className="lg-profile-avatar" aria-hidden="true">
                    {drawerAvatarUrl ? (
                      <img src={drawerAvatarUrl} alt="" className="lg-profile-avatar-img" />
                    ) : (
                      initials
                    )}
                  </span>
                  <span className="lg-profile-meta">
                    <span className="lg-profile-name">{effectiveName}</span>
                    <span className="lg-profile-role">
                      {isAdmin ? "Administrator" : "Student"}
                    </span>
                  </span>
                  <ChevronUp size={15} className="lg-profile-chevron" aria-hidden="true" />
                </button>

                {drawerAccountOpen && (
                  <div className="lg-sidebar-account-menu" role="menu">
                    {!isAdmin && (
                      <Link
                        to="/profile"
                        className="lg-menu-item"
                        role="menuitem"
                        onClick={() => {
                          setDrawerAccountOpen(false);
                          setDrawerOpen(false);
                        }}
                      >
                        <User size={15} aria-hidden="true" />
                        <span>Profile</span>
                      </Link>
                    )}
                    <button
                      type="button"
                      className="lg-menu-item lg-menu-item-danger"
                      role="menuitem"
                      onClick={() => void handleLogout()}
                    >
                      <LogOut size={15} aria-hidden="true" />
                      <span>Log Out</span>
                    </button>
                  </div>
                )}
              </div>
            </div>
          </aside>
        </div>
      )}
    </>
  );
};
