import React from "react";
import { Link, Outlet } from "react-router-dom";
import { useAuth } from "../features/auth/AuthContext";
import { Navbar, SidebarNav } from "./Navbar";

export const Layout: React.FC = () => {
  const { isAuthenticated } = useAuth();
  const currentYear = new Date().getFullYear();

  return (
    <div className={`sp-outer-canvas ${isAuthenticated ? "is-signed-in" : "is-guest"}`}>
      <div className={`sp-workspace-frame ${isAuthenticated ? "has-sidebar" : ""}`}>
        {isAuthenticated && <SidebarNav />}

        <div className="sp-workspace-main">
          <Navbar />
          <main className="sp-main-content">
            <Outlet />
          </main>
          <footer className="sp-workspace-footer">
            <div className="sp-workspace-footer-inner">
              <span>Copyright © {currentYear} ScholarPal. All rights reserved.</span>
              <nav className="sp-footer-links" aria-label="Legal">
                <Link to="/privacy" className="sp-footer-link">
                  Privacy Notice
                </Link>
                <Link to="/terms" className="sp-footer-link">
                  Terms of Service
                </Link>
              </nav>
              <span className="sp-footer-region">Malaysia</span>
            </div>
          </footer>
        </div>
      </div>
    </div>
  );
};
