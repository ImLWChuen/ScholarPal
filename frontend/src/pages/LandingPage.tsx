import { useState } from "react";
import { ArrowRight, GraduationCap } from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../features/auth/AuthContext";
import "./landing.css";

const questions = [
  ["Is tuition covered?", "Can I study abroad?", "When do applications close?"],
  ["What grades do I need?", "Is there a living allowance?", "Which documents do I need?"],
  ["Can I apply for a master’s?", "Are there engineering awards?", "Where do I apply?"],
];

export function LandingPage() {
  const { user } = useAuth();
  const [firstScene] = useState(() => Math.floor(Math.random() * questions.length));

  return (
    <div className="landing">
      <header className="landing-header">
        <Link className="landing-brand" to="/">
          <GraduationCap aria-hidden="true" /> ScholarPal
        </Link>
        <nav aria-label="Public navigation">
          {user ? (
            <Link to={user.role === "administrator" ? "/admin" : "/dashboard"}>Workspace</Link>
          ) : (
            <>
              <Link to="/login">Sign in</Link>
              <Link className="landing-signup" to="/register">Create account</Link>
            </>
          )}
        </nav>
      </header>
      <main className="landing-hero">
        <section className="landing-copy" aria-labelledby="landing-heading">
          <h1 id="landing-heading">Find your next <em>scholarship.</em></h1>
          <p>Explore funding for your studies in Malaysia, understand the requirements, and prepare your applications in one place.</p>
          <Link className="landing-action" to="/scholarships">
            Explore scholarships <ArrowRight size={20} aria-hidden="true" />
          </Link>
        </section>
        <div className="landing-scene" aria-hidden="true">
          <div className="landing-questions">
            {questions.map((_, index) => (
              <div className={`landing-question-set scene-${index}`} key={index}>
                {questions[(firstScene + index) % questions.length].map(question => <span key={question}>{question}</span>)}
              </div>
            ))}
          </div>
          <img src="/images/scholarpal-students.webp" alt="" width="1448" height="1086" />
        </div>
      </main>
    </div>
  );
}
