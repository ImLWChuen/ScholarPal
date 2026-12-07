import { Link, Outlet } from "react-router-dom";
import { Navbar, SidebarNav } from "./Navbar";
import "./workspace-navigation.css";
import "../styles/liquid-glass-dashboard.css";

export function Layout() {
  return (
    <div className="lg-app-shell">
      <SidebarNav />
      <div className="lg-main-column">
        <div className="lg-topbar-card">
          <Navbar />
        </div>
        <div className="lg-workspace-canvas">
          <main className="lg-content-outlet">
            <Outlet />
          </main>
        </div>
        <footer className="lg-footer">
          <span>Copyright © {new Date().getFullYear()} ScholarPal. All rights reserved.</span>
          <nav className="lg-footer-links" aria-label="Legal">
            <Link to="/privacy">Privacy Notice</Link>
            <Link to="/terms">Terms of Service</Link>
          </nav>
          <span>Malaysia</span>
        </footer>
      </div>
    </div>
  );
}
