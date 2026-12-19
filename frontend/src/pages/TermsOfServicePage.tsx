import React from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft } from "lucide-react";

export const TermsOfServicePage: React.FC = () => {
  const navigate = useNavigate();

  const handleBack = () => {
    if (window.history.length > 1) {
      navigate(-1);
      return;
    }
    window.close();
    navigate("/register");
  };

  return (
    <div className="signin-canvas">
      <div className="legal-shell">
        <div className="legal-top-bar">
          <button type="button" className="signin-back-link legal-back-btn" onClick={handleBack}>
            <ArrowLeft size={14} aria-hidden="true" />
            <span>Back</span>
          </button>
        </div>

        <article className="legal-article">
          <h1 className="signin-heading">Terms of Service</h1>
          <p className="legal-meta">Effective date: 2 December 2026 · Version 2026-12-02</p>

          <section className="legal-section">
            <h2>1. What ScholarPal provides</h2>
            <p>
              ScholarPal (developed by CAT304 Group 2, School of Computer Sciences, Universiti Sains
              Malaysia) provides a scholarship discovery catalogue, deterministic eligibility
              estimates, document readiness checklists, interview conflict checks, and award offer
              comparison tools for students.
            </p>
          </section>

          <section className="legal-section">
            <h2>2. Advisory nature of eligibility estimates</h2>
            <p>
              Eligibility results shown on ScholarPal are <strong>advisory estimates</strong>{" "}
              computed from recorded criteria and the profile information you choose to enter.
              Scholarship providers verify official documents and make all final shortlisting,
              interview, and award decisions.
            </p>
          </section>

          <section className="legal-section">
            <h2>3. Official portal submissions</h2>
            <p>
              ScholarPal does not submit applications on your behalf. You are responsible for
              reviewing official scholarship terms and submitting your application directly on each
              provider’s official portal before their closing deadline.
            </p>
          </section>

          <section className="legal-section">
            <h2>4. Accounts, accuracy, and acceptable use</h2>
            <p>
              You agree to provide accurate registration information, keep your sign-in credentials
              secure, and use ScholarPal only for lawful educational and administrative purposes.
            </p>
          </section>

          <section className="legal-section">
            <h2>5. Contact and data handling</h2>
            <p>
              Information about how ScholarPal collects and uses personal data is set out in our{" "}
              <Link to="/privacy" className="signin-register-link">
                Privacy Policy
              </Link>
              . Questions about these Terms may be directed to the ScholarPal project team via{" "}
              <a href="mailto:support@scholarpal.my" className="signin-register-link">
                support@scholarpal.my
              </a>
              .
            </p>
          </section>
        </article>

        <footer className="signin-auth-footer">
          <Link to="/privacy" className="signin-legal-link">
            Privacy Policy
          </Link>
          <span aria-hidden="true">·</span>
          <Link to="/login" className="signin-legal-link">
            Sign in
          </Link>
          <span aria-hidden="true">·</span>
          <Link to="/scholarships" className="signin-legal-link">
            Scholarships
          </Link>
        </footer>
      </div>
    </div>
  );
};
