import { Link, Outlet } from "react-router-dom";
import { Navbar } from "./Navbar";
import "./workspace-navigation.css";

export function Layout() {

  return (
    <div className="app-container workspace-shell">
      <Navbar />
      <main className="content-container">
        <Outlet />
      </main>
      <footer className="sp-workspace-footer">
        <div className="sp-workspace-footer-inner">
          <span>Copyright © {new Date().getFullYear()} ScholarPal. All rights reserved.</span>
          <nav className="sp-footer-links" aria-label="Legal">
            <Link className="sp-footer-link" to="/privacy">Privacy Notice</Link>
            <Link className="sp-footer-link" to="/terms">Terms of Service</Link>
          </nav>
          <span className="sp-footer-region">Malaysia</span>
        </div>
      </footer>
    </div>
  );
}
