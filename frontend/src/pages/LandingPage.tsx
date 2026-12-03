import {
  AlertCircle,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  GraduationCap,
  HelpCircle,
  KanbanSquare,
  Search,
} from "lucide-react";
import { Link } from "react-router-dom";
import { HeroChibiScene } from "../components/HeroChibiScene";
import { useAuth } from "../features/auth/AuthContext";
import "./landing.css";

export function LandingPage() {
  const { user } = useAuth();
  const workspacePath = user?.role === "administrator" ? "/admin" : "/dashboard";
  const currentYear = new Date().getFullYear();

  return (
    <div className="landing">
      <div className="landing-shell">
        <header className="landing-header">
          <Link className="landing-brand" to="/">
            <GraduationCap size={24} aria-hidden="true" />
            <span>ScholarPal</span>
          </Link>
          <nav className="landing-nav" aria-label="Public navigation">
            {user ? (
              <Link className="landing-nav-cta" to={workspacePath}>
                Workspace
              </Link>
            ) : (
              <>
                <Link className="landing-nav-link" to="/login">
                  Sign in
                </Link>
                <Link className="landing-nav-cta" to="/register">
                  Create account
                </Link>
              </>
            )}
          </nav>
        </header>

        <main>
          {/* 1. Hero Section */}
          <section className="landing-hero" aria-labelledby="landing-heading">
            <div className="landing-hero-copy">
              <h1 id="landing-heading">
                Find your next
                <br />
                <span className="landing-h1-accent">scholarship.</span>
              </h1>
              <p className="landing-hero-lead">
                Explore funding for your studies in Malaysia, check your eligibility clearly,
                and keep every application deadline in one calm workspace.
              </p>
              <div className="landing-hero-actions">
                <Link className="landing-primary-btn" to="/scholarships">
                  <span>Explore scholarships</span>
                  <ArrowRight size={18} aria-hidden="true" />
                </Link>
              </div>
            </div>

            <div className="landing-hero-media">
              <HeroChibiScene />
            </div>
          </section>

          {/* 2. Student Problem */}
          <section className="landing-section landing-problem" aria-labelledby="problem-heading">
            <div className="landing-collage" aria-hidden="true">
              <div className="landing-collage-tile">
                <img src="/images/login-library-books.jpg" alt="" />
              </div>
              <div className="landing-collage-tile">
                <img src="/images/register-library-group.jpg" alt="" />
              </div>
              <div className="landing-collage-tile">
                <img src="/images/login-students-studying.jpg" alt="" />
              </div>
              <Link to="/scholarships" className="landing-collage-note">
                <span>Compare requirements and deadlines in one place</span>
                <ArrowUpRight size={18} aria-hidden="true" />
              </Link>
            </div>

            <div className="landing-section-copy">
              <p className="landing-eyebrow">The challenge</p>
              <h2 id="problem-heading">Scholarship details are scattered.</h2>
              <p>
                Malaysian scholarship providers publish rules, allowances, and closing dates
                across separate PDFs and portals. Students end up juggling browser tabs,
                guessing whether they meet minimum grades, or missing document deadlines.
              </p>
              <Link className="landing-text-link" to="/scholarships">
                <span>Browse the scholarship catalogue</span>
                <ArrowRight size={16} aria-hidden="true" />
              </Link>
            </div>
          </section>

          {/* 3. How ScholarPal Helps */}
          <section className="landing-section landing-benefits" aria-labelledby="benefits-heading">
            <div className="landing-section-head">
              <p className="landing-eyebrow">How ScholarPal helps</p>
              <h2 id="benefits-heading">Clear tools from discovery to interview day</h2>
            </div>

            <div className="landing-benefits-grid">
              <article className="landing-benefit-card">
                <div className="landing-benefit-icon" aria-hidden="true">
                  <Search size={20} />
                </div>
                <h3>Discover scholarships</h3>
                <p>
                  Search undergraduate and postgraduate awards in Malaysia by provider, study
                  level, and closing date in Malaysian time.
                </p>
              </article>

              <article className="landing-benefit-card">
                <div className="landing-benefit-icon" aria-hidden="true">
                  <CheckCircle2 size={20} />
                </div>
                <h3>Understand requirements</h3>
                <p>
                  See which criteria you meet, which ones need clarification, and run what-if
                  checks without changing your saved profile.
                </p>
              </article>

              <article className="landing-benefit-card">
                <div className="landing-benefit-icon" aria-hidden="true">
                  <KanbanSquare size={20} />
                </div>
                <h3>Track applications</h3>
                <p>
                  Prepare document checklists, spot overlapping interview slots early, and
                  compare scholarship offers side by side.
                </p>
              </article>
            </div>
          </section>

          {/* 4. Product in Practice */}
          <section className="landing-section landing-preview" aria-labelledby="preview-heading">
            <div className="landing-section-copy">
              <p className="landing-eyebrow">Product in practice</p>
              <h2 id="preview-heading">Know what an award covers before you apply</h2>
              <p>
                Every scholarship page brings together funding coverage, official closing dates,
                and requirement-by-requirement checks so you can decide quickly where to focus.
              </p>
              <Link className="landing-primary-btn" to="/scholarships">
                <span>Explore scholarships</span>
                <ArrowRight size={18} aria-hidden="true" />
              </Link>
            </div>

            <div className="landing-preview-card" aria-label="Illustrative scholarship preview">
              <div className="landing-preview-badge">Illustrative example</div>
              <div className="landing-preview-header">
                <div>
                  <h3>Yayasan Khazanah Global Scholarship</h3>
                  <p>Yayasan Khazanah · Full tuition + monthly allowance</p>
                </div>
                <span className="landing-preview-date">Closes 16 Dec (MYT)</span>
              </div>

              <ul className="landing-preview-list">
                <li>
                  <span className="landing-req-name">Minimum CGPA 3.50</span>
                  <span className="landing-req-pill is-met">
                    <CheckCircle2 size={14} aria-hidden="true" />
                    <span>Meets requirement</span>
                  </span>
                </li>
                <li>
                  <span className="landing-req-name">Malaysian citizenship</span>
                  <span className="landing-req-pill is-met">
                    <CheckCircle2 size={14} aria-hidden="true" />
                    <span>Meets requirement</span>
                  </span>
                </li>
                <li>
                  <span className="landing-req-name">Household income check</span>
                  <span className="landing-req-pill is-clarify">
                    <HelpCircle size={14} aria-hidden="true" />
                    <span>Needs clarification</span>
                  </span>
                </li>
                <li>
                  <span className="landing-req-name">Application stage</span>
                  <span className="landing-req-pill is-prep">
                    <AlertCircle size={14} aria-hidden="true" />
                    <span>3 of 5 documents ready</span>
                  </span>
                </li>
              </ul>
            </div>
          </section>

          {/* 5. Closing Action */}
          <section className="landing-closing" aria-labelledby="closing-heading">
            <div>
              <h2 id="closing-heading">Ready to find scholarships that fit?</h2>
              <p>
                Browse verified opportunities as a guest or create a free student account to
                track your checklists and deadlines.
              </p>
            </div>
            <div className="landing-closing-actions">
              <Link className="landing-primary-btn" to="/scholarships">
                <span>Explore scholarships</span>
                <ArrowRight size={18} aria-hidden="true" />
              </Link>
              {!user && (
                <Link className="landing-secondary-btn" to="/register">
                  Create student account
                </Link>
              )}
            </div>
          </section>
        </main>

        <footer className="landing-footer">
          <span>Copyright © {currentYear} ScholarPal. All rights reserved.</span>
          <nav className="landing-footer-links" aria-label="Legal">
            <Link to="/privacy">Privacy Notice</Link>
            <Link to="/terms">Terms of Service</Link>
          </nav>
          <span>Malaysia</span>
        </footer>
      </div>
    </div>
  );
}
