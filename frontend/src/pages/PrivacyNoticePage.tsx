import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Globe } from "lucide-react";

type Lang = "en" | "ms";

export const PrivacyNoticePage: React.FC = () => {
  const [lang, setLang] = useState<Lang>("en");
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
      <div className="legal-shell" lang={lang}>
        <div className="legal-top-bar">
          <button type="button" className="signin-back-link legal-back-btn" onClick={handleBack}>
            <ArrowLeft size={14} aria-hidden="true" />
            <span>{lang === "en" ? "Back" : "Kembali"}</span>
          </button>

          <div className="legal-lang-switch" role="group" aria-label="Language switch">
            <Globe size={14} aria-hidden="true" />
            <button
              type="button"
              lang="en"
              className={`legal-lang-btn ${lang === "en" ? "active" : ""}`}
              onClick={() => setLang("en")}
              aria-pressed={lang === "en"}
            >
              English
            </button>
            <button
              type="button"
              lang="ms"
              className={`legal-lang-btn ${lang === "ms" ? "active" : ""}`}
              onClick={() => setLang("ms")}
              aria-pressed={lang === "ms"}
            >
              Bahasa Malaysia
            </button>
          </div>
        </div>

        {lang === "en" ? (
          <article className="legal-article">
            <h1 className="signin-heading">Privacy Policy</h1>
            <p className="legal-meta">Effective date: 2 December 2026 · Version 2026-12-02</p>

            <section className="legal-section">
              <h2>1. Who operates ScholarPal</h2>
              <p>
                ScholarPal is a student scholarship discovery, eligibility estimation, and
                application preparation platform operated by CAT304 Group 2, School of Computer
                Sciences, Universiti Sains Malaysia.
              </p>
            </section>

            <section className="legal-section">
              <h2>2. Information we collect and where it comes from</h2>
              <p>
                <strong>Account data collected at registration:</strong> When you create an account
                with email, we collect your full name, email address, a salted Argon2id password
                hash, and the version and timestamp of your Terms of Service acceptance. When you
                sign in with Google or Apple, we receive your verified provider subject ID, email
                address (including Apple private relay addresses if chosen), and your name if
                provided on first authorisation.
              </p>
              <p>
                <strong>Profile data collected later for matching:</strong> After registration, you
                may optionally add academic and demographic details in your Student Profile, such as
                study level, citizenship, state of origin, CGPA, field of study, subject grades, and
                monthly household income. Household income is optional and remains undisclosed
                (null) unless you enter it; it is used solely for need-based eligibility matching.
              </p>
              <p>
                <strong>Preparation records:</strong> We store your saved scholarship applications,
                document readiness checklist flags, preparation tasks, interview dates, and award
                offer comparisons.
              </p>
            </section>

            <section className="legal-section">
              <h2>3. Required vs. optional fields</h2>
              <p>
                Your full name, email address, authentication credential (password or Google/Apple
                link), and Terms of Service acceptance are required to create and secure your
                account. Without them, an account cannot be created. Profile fields such as
                household income or CGPA are optional; omitting them never prevents account creation
                and simply marks related scholarship criteria as needing clarification.
              </p>
            </section>

            <section className="legal-section">
              <h2>4. Why we use your information and who receives it</h2>
              <p>
                We use your account and profile information strictly to authenticate your session,
                enforce per-student record isolation, run deterministic eligibility estimates, and
                track your preparation checklists. ScholarPal does not auto-submit applications to
                scholarship providers. When you follow a link to apply on an official provider’s
                external portal, any information you submit there is governed by that provider’s
                own privacy policy.
              </p>
              <p>
                External AI extraction and verification services (such as LLM APIs and Jev by
                TypeSafe AI), when configured, process public scholarship announcements rather than
                student profile decisions. If the optional conversational assistant is enabled with
                an external AI provider, only the text needed to identify attributes is sent, never
                your full saved profile or uploaded files.
              </p>
            </section>

            <section className="legal-section">
              <h2>5. Your rights, choices, and questions</h2>
              <p>
                You can view, update, or delete your reusable Student Profile at any time from your
                workspace. Any optional data-sharing or communication preferences are separate from
                account creation and are never required to use ScholarPal. To request access,
                correction, or ask privacy questions, contact{" "}
                <a href="mailto:privacy@scholarpal.my" className="signin-register-link">
                  privacy@scholarpal.my
                </a>
                .
              </p>
            </section>
          </article>
        ) : (
          <article className="legal-article">
            <h1 className="signin-heading">Notis Privasi</h1>
            <p className="legal-meta">Tarikh kuat kuasa: 2 Disember 2026 · Versi 2026-12-02</p>

            <section className="legal-section">
              <h2>1. Siapa yang mengendalikan ScholarPal</h2>
              <p>
                ScholarPal ialah platform penemuan biasiswa pelajar, anggaran kelayakan, dan
                persediaan permohonan yang dibangunkan oleh Kumpulan 2 CAT304, Pusat Pengajian Sains
                Komputer, Universiti Sains Malaysia.
              </p>
            </section>

            <section className="legal-section">
              <h2>2. Maklumat yang dikumpul dan sumbernya</h2>
              <p>
                <strong>Data akaun yang dikumpul semasa pendaftaran:</strong> Apabila anda mencipta
                akaun melalui e-mel, kami mengumpul nama penuh, alamat e-mel, cincangan kata laluan
                Argon2id, serta versi dan cap masa penerimaan Terma Perkhidmatan. Apabila anda
                log masuk dengan Google atau Apple, kami menerima pengecam subjek pembekal yang
                disahkan, alamat e-mel (termasuk e-mel geganti peribadi Apple jika dipilih), dan
                nama anda jika diberikan semasa kebenaran pertama.
              </p>
              <p>
                <strong>Data profil yang dikumpul kemudian untuk padanan:</strong> Selepas
                pendaftaran, anda boleh memilih untuk menambah butiran akademik dan demografi dalam
                Profil Pelajar, seperti tahap pengajian, kewarganegaraan, negeri asal, PNGK (CGPA),
                bidang pengajian, gred subjek, dan pendapatan bulanan isi rumah. Pendapatan isi
                rumah adalah pilihan dan kekal tidak didedahkan (null) melainkan anda
                memasukkannya; ia digunakan semata-mata untuk padanan kelayakan berasaskan keperluan.
              </p>
              <p>
                <strong>Rekod persediaan:</strong> Kami menyimpan permohonan biasiswa yang
                disimpan, status kesediaan senarai semak dokumen, tugasan persediaan, tarikh temu
                duga, dan perbandingan tawaran.
              </p>
            </section>

            <section className="legal-section">
              <h2>3. Medan wajib berbanding medan pilihan</h2>
              <p>
                Nama penuh, alamat e-mel, kelayakan pengesahan (kata laluan atau pautan
                Google/Apple), dan penerimaan Terma Perkhidmatan diperlukan untuk mencipta dan
                melindungi akaun anda. Tanpanya, akaun tidak dapat dicipta. Medan profil seperti
                pendapatan isi rumah atau PNGK adalah pilihan; mengabaikannya tidak menghalang
                penciptaan akaun dan hanya menandakan kriteria berkaitan sebagai memerlukan
                penjelasan lanjut.
              </p>
            </section>

            <section className="legal-section">
              <h2>4. Tujuan penggunaan dan penerima maklumat</h2>
              <p>
                Kami menggunakan maklumat akaun dan profil anda semata-mata untuk mengesahkan sesi
                anda, menguatkuasakan pengasingan rekod setiap pelajar, menjalankan anggaran
                kelayakan deterministik, dan menjejak senarai semak persediaan anda. ScholarPal
                tidak menghantar permohonan secara automatik kepada penyedia biasiswa. Apabila anda
                mengikuti pautan untuk memohon di portal rasmi penyedia luar, sebarang maklumat yang
                anda serahkan tertakluk kepada notis privasi penyedia tersebut.
              </p>
              <p>
                Perkhidmatan pengekstrakan dan pengesahan AI luar (seperti API LLM dan Jev oleh
                TypeSafe AI), apabila dikonfigurasikan, digunakan untuk memproses pengumuman
                biasiswa awam dan bukan untuk keputusan kelayakan profil pelajar.
              </p>
            </section>

            <section className="legal-section">
              <h2>5. Hak, pilihan, dan pertanyaan anda</h2>
              <p>
                Anda boleh melihat, mengemas kini, atau memadamkan Profil Pelajar anda pada bila-bila
                masa dari ruang kerja anda. Sebarang pilihan perkongsian data atau komunikasi
                tambahan adalah berasingan daripada penciptaan akaun dan tidak pernah diwajibkan
                untuk menggunakan ScholarPal. Untuk meminta akses, pembetulan, atau mengemukakan
                soalan privasi, hubungi{" "}
                <a href="mailto:privacy@scholarpal.my" className="signin-register-link">
                  privacy@scholarpal.my
                </a>
                .
              </p>
            </section>
          </article>
        )}

        <footer className="signin-auth-footer">
          <Link to="/terms" className="signin-legal-link">
            {lang === "en" ? "Terms of Service" : "Terma Perkhidmatan"}
          </Link>
          <span aria-hidden="true">·</span>
          <Link to="/login" className="signin-legal-link">
            {lang === "en" ? "Sign in" : "Log masuk"}
          </Link>
          <span aria-hidden="true">·</span>
          <Link to="/scholarships" className="signin-legal-link">
            {lang === "en" ? "Scholarships" : "Biasiswa"}
          </Link>
        </footer>
      </div>
    </div>
  );
};
