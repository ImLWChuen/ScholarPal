import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  GraduationCap,
  HelpCircle,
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
            {/* Subtle decals masked out behind the centered hero copy */}
            <svg className="landing-hero-decals" width="100%" height="100%" aria-hidden="true">
              <defs>
                <radialGradient id="spCopyClearGrad" cx="50%" cy="28%" r="42%" fx="50%" fy="28%">
                  <stop offset="0%" stopColor="#000000" />
                  <stop offset="62%" stopColor="#000000" />
                  <stop offset="100%" stopColor="#ffffff" />
                </radialGradient>
                <mask id="spDecalsCopyMask">
                  <rect width="100%" height="100%" fill="#ffffff" />
                  <ellipse cx="50%" cy="26%" rx="38%" ry="28%" fill="url(#spCopyClearGrad)" />
                </mask>
                <pattern
                  id="spHeroDecalsPattern"
                  width="240"
                  height="180"
                  patternUnits="userSpaceOnUse"
                >
                  <g
                    fill="none"
                    stroke="#C28B0C"
                    strokeWidth="1.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    opacity="0.13"
                  >
                    {/* Backpack with star */}
                    <g transform="translate(22 24) rotate(-8)">
                      <rect x="0" y="6" width="28" height="34" rx="10" />
                      <path d="M8 6 V 2 A 6 6 0 0 1 20 2 V 6" />
                      <rect x="6" y="23" width="16" height="12" rx="3" />
                      <polygon points="14,10 15.6,13.4 19.3,13.9 16.6,16.5 17.3,20.2 14,18.4 10.7,20.2 11.4,16.5 8.7,13.9 12.4,13.4" />
                    </g>
                    {/* Spiral notebook */}
                    <g transform="translate(88 18) rotate(14)">
                      <rect x="0" y="0" width="24" height="30" rx="3" />
                      <path d="M5 7 H 19 M5 13 H 19 M5 19 H 14" />
                      <path d="M-2 5 H 2 M-2 11 H 2 M-2 17 H 2 M-2 23 H 2" />
                    </g>
                    {/* Award ribbon */}
                    <g transform="translate(154 22) rotate(-12)">
                      <circle cx="12" cy="12" r="10" />
                      <path d="M12 7 V 17 M10 9 L 12 7" />
                      <path d="M7 20 L 4 32 L 10 28 L 12 33 M17 20 L 20 32 L 14 28 L 12 33" />
                    </g>
                    {/* Pen */}
                    <g transform="translate(204 34) rotate(32)">
                      <rect x="0" y="0" width="7" height="28" rx="2" />
                      <polygon points="0,28 7,28 3.5,35" />
                    </g>
                    {/* Graduation cap */}
                    <g transform="translate(46 98) rotate(10)">
                      <polygon points="18,0 36,9 18,18 0,9" />
                      <path d="M7 13 V 22 Q 18 27 29 22 V 13" />
                      <path d="M33 11 V 22" />
                    </g>
                    {/* Envelope */}
                    <g transform="translate(116 96) rotate(-14)">
                      <rect x="0" y="0" width="30" height="20" rx="3" />
                      <path d="M1 2 L 15 12 L 29 2" />
                    </g>
                    {/* Open book */}
                    <g transform="translate(178 102) rotate(16)">
                      <path d="M0 4 Q 9 0 18 5 Q 27 0 36 4 V 24 Q 27 20 18 25 Q 9 20 0 24 Z" />
                      <path d="M18 5 V 25" />
                    </g>
                    {/* Paperclips & tiny stars */}
                    <path d="M16 142 A 4 4 0 0 1 24 142 V 154 A 3 3 0 0 1 18 154 V 144" />
                    <path d="M94 148 L 96 153 L 101 153 L 97 156 L 98 161 L 94 158 L 90 161 L 91 156 L 87 153 L 92 153 Z" />
                    <path d="M214 146 A 4 4 0 0 1 222 146 V 158 A 3 3 0 0 1 216 158 V 148" />
                  </g>
                </pattern>
              </defs>
              <rect
                width="100%"
                height="100%"
                fill="url(#spHeroDecalsPattern)"
                mask="url(#spDecalsCopyMask)"
              />
            </svg>

            <div className="landing-hero-copy">
              <h1 id="landing-heading">
                Find your next
                <br />
                <span className="landing-h1-accent">scholarship.</span>
              </h1>
              <p className="landing-hero-lead">
                Explore funding for your studies, check your eligibility clearly,
                and keep every application deadline in one workspace.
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
            <div className="landing-collage">
              <div className="landing-collage-tile landing-collage-lead">
                <img
                  src="/images/register-library-group.jpg"
                  alt="Three students sitting together looking down at an open book"
                />
              </div>
              <div className="landing-collage-tile landing-collage-side">
                <img
                  src="/images/login-library-books.jpg"
                  alt="Students studying beside stacks of books in a library"
                />
              </div>
              <div className="landing-collage-tile landing-collage-side-bottom">
                <img
                  src="/images/login-students-studying.jpg"
                  alt="Students celebrating together around a laptop in the library"
                />
              </div>
            </div>

            <div className="landing-section-copy landing-problem-copy">
              <h2 id="problem-heading">One scholarship. Several places to check.</h2>
              <p>
                The minimum CGPA might be in a PDF, the allowance on a provider’s website,
                and the deadline in an application portal. ScholarPal brings those details
                together so you can decide what’s worth applying for.
              </p>
              <Link className="landing-text-link" to="/scholarships">
                <span>Explore Scholarships</span>
                <ArrowRight size={16} aria-hidden="true" />
              </Link>
            </div>
          </section>

          {/* 3. From Scholarship Search to Interview Day */}
          <section className="landing-section landing-benefits" aria-labelledby="benefits-heading">
            <div className="landing-section-head">
              <h2 id="benefits-heading">From scholarship search to interview day</h2>
            </div>

            <div className="landing-benefits-grid">
              <article className="landing-benefit-card">
                <div className="landing-benefit-preview">
                  <img
                    src="/images/campus-library-students.jpg"
                    alt="University students browsing scholarship options together on campus"
                  />
                </div>
                <div className="landing-benefit-body">
                  <span className="landing-benefit-tag">Catalogue</span>
                  <h3>Discover scholarships</h3>
                  <p>
                    Find Malaysian scholarships by provider, study level, and closing date.
                  </p>
                </div>
              </article>

              <article className="landing-benefit-card landing-benefit-card--warm">
                <div className="landing-benefit-preview">
                  <img
                    src="/images/register-library-discussion.jpg"
                    alt="Students reviewing scholarship eligibility requirements together"
                  />
                </div>
                <div className="landing-benefit-body">
                  <span className="landing-benefit-tag landing-benefit-tag--gold">Eligibility</span>
                  <h3>Understand requirements</h3>
                  <p>
                    See which criteria you meet and what you still need to confirm.
                  </p>
                </div>
              </article>

              <article className="landing-benefit-card">
                <div className="landing-benefit-preview">
                  <img
                    src="/images/register-library-shelves.jpg"
                    alt="Students organizing documents and deadlines in the library"
                  />
                </div>
                <div className="landing-benefit-body">
                  <span className="landing-benefit-tag landing-benefit-tag--ink">Checklist</span>
                  <h3>Track applications</h3>
                  <p>
                    Keep your documents, deadlines, and interview details together.
                  </p>
                </div>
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
