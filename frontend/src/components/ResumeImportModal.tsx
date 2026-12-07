import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, FileText, FileUp, Sparkles, X } from "lucide-react";
import {
  DocumentExtractionError,
  extractTextFromDocument,
  ExtractionProgress,
  ExtractionResult,
  SUPPORTED_DOCUMENT_ACCEPT,
} from "../utils/documentTextExtractor";
import {
  Confidence,
  parseResumeText,
  ParsedField,
  ParsedResume,
  ResumeFieldKey,
} from "../utils/resumeParser";
import type {
  AcademicQualificationItem,
  LeadershipHighlightItem,
} from "../utils/profileMedia";

export interface ResumeImportSelection {
  fields: Partial<Record<ResumeFieldKey, string>>;
  qualifications: AcademicQualificationItem[];
  leadership: LeadershipHighlightItem[];
}

interface ResumeImportModalProps {
  open: boolean;
  onClose: () => void;
  onApply: (selection: ResumeImportSelection) => void;
  /** Current profile values, used to flag unchanged fields and overwrites. */
  currentValues: Partial<Record<ResumeFieldKey, string>>;
}

type Stage = "choose" | "processing" | "review" | "error";

const METHOD_LABEL: Record<ExtractionResult["method"], string> = {
  "plain-text": "Text file",
  "pdf-text": "PDF text layer",
  "pdf-ocr": "PDF (OCR)",
  docx: "Word document",
  "image-ocr": "Image (OCR)",
};

const CONFIDENCE_LABEL: Record<Confidence, string> = {
  high: "High",
  medium: "Medium",
  low: "Low – verify",
};

const GROUPS: { title: string; keys: ResumeFieldKey[] }[] = [
  {
    title: "Personal",
    keys: ["firstName", "lastName", "dateOfBirth", "nationality", "citizenship", "stateOfOrigin"],
  },
  {
    title: "Contact",
    keys: ["email", "secondaryEmail", "phoneCountryCode", "phone", "portfolioUrl", "residentialAddress"],
  },
  {
    title: "Current Study",
    keys: [
      "studyLevel",
      "enrollmentStatus",
      "institution",
      "fieldOfStudy",
      "intendedField",
      "cgpa",
      "graduationYear",
    ],
  },
];

const norm = (s: string | undefined) => (s ?? "").trim().toLowerCase().replace(/\s+/g, " ");

export const ResumeImportModal: React.FC<ResumeImportModalProps> = ({
  open,
  onClose,
  onApply,
  currentValues,
}) => {
  const [stage, setStage] = useState<Stage>("choose");
  const [fileName, setFileName] = useState("");
  const [progress, setProgress] = useState<ExtractionProgress | null>(null);
  const [errorMsg, setErrorMsg] = useState("");
  const [extraction, setExtraction] = useState<ExtractionResult | null>(null);
  const [parsed, setParsed] = useState<ParsedResume | null>(null);
  const [values, setValues] = useState<Partial<Record<ResumeFieldKey, string>>>({});
  const [checked, setChecked] = useState<Partial<Record<ResumeFieldKey, boolean>>>({});
  const [qualChecked, setQualChecked] = useState<Record<string, boolean>>({});
  const [leadChecked, setLeadChecked] = useState<Record<string, boolean>>({});
  const [dragOver, setDragOver] = useState(false);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const runIdRef = useRef(0);

  const reset = useCallback(() => {
    runIdRef.current += 1;
    setStage("choose");
    setFileName("");
    setProgress(null);
    setErrorMsg("");
    setExtraction(null);
    setParsed(null);
    setValues({});
    setChecked({});
    setQualChecked({});
    setLeadChecked({});
    setDragOver(false);
  }, []);

  useEffect(() => {
    if (open) reset();
  }, [open, reset]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const processFile = useCallback(
    async (file: File) => {
      const runId = ++runIdRef.current;
      setFileName(file.name);
      setStage("processing");
      setProgress({ stage: "reading", message: `Reading ${file.name}…` });
      setErrorMsg("");
      try {
        const result = await extractTextFromDocument(file, (p) => {
          if (runIdRef.current === runId) setProgress(p);
        });
        if (runIdRef.current !== runId) return;

        if (result.text.replace(/\s/g, "").length < 20) {
          throw new DocumentExtractionError(
            "No readable text was found in this document. Try a clearer scan or a text-based PDF/DOCX."
          );
        }

        const parsedResume = parseResumeText(result.text);
        if (parsedResume.detectedCount === 0) {
          throw new DocumentExtractionError(
            "The document was read, but no profile information could be recognised. Make sure it is a resume, CV, or academic transcript."
          );
        }

        const nextValues: Partial<Record<ResumeFieldKey, string>> = {};
        const nextChecked: Partial<Record<ResumeFieldKey, boolean>> = {};
        for (const f of parsedResume.fields) {
          nextValues[f.key] = f.value;
          const unchanged = norm(currentValues[f.key]) === norm(f.value);
          nextChecked[f.key] = f.confidence !== "low" && !unchanged;
        }
        setExtraction(result);
        setParsed(parsedResume);
        setValues(nextValues);
        setChecked(nextChecked);
        setQualChecked(Object.fromEntries(parsedResume.qualifications.map((q) => [q.id, true])));
        setLeadChecked(Object.fromEntries(parsedResume.leadership.map((l) => [l.id, true])));
        setStage("review");
      } catch (err) {
        if (runIdRef.current !== runId) return;
        setErrorMsg(
          err instanceof DocumentExtractionError
            ? err.message
            : "Something went wrong while reading this document. Please try another file."
        );
        setStage("error");
      }
    },
    [currentValues]
  );

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) void processFile(f);
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f) void processFile(f);
  };

  const fieldByKey = useMemo(() => {
    const map = new Map<ResumeFieldKey, ParsedField>();
    parsed?.fields.forEach((f) => map.set(f.key, f));
    return map;
  }, [parsed]);

  const selectedCount =
    Object.entries(checked).filter(([k, v]) => v && fieldByKey.has(k as ResumeFieldKey)).length +
    Object.values(qualChecked).filter(Boolean).length +
    Object.values(leadChecked).filter(Boolean).length;

  const handleApply = () => {
    if (!parsed) return;
    const fields: Partial<Record<ResumeFieldKey, string>> = {};
    for (const f of parsed.fields) {
      const v = (values[f.key] ?? "").trim();
      if (checked[f.key] && v) fields[f.key] = v;
    }
    onApply({
      fields,
      qualifications: parsed.qualifications.filter((q) => qualChecked[q.id]),
      leadership: parsed.leadership.filter((l) => leadChecked[l.id]),
    });
  };

  const setAll = (value: boolean) => {
    if (!parsed) return;
    setChecked(Object.fromEntries(parsed.fields.map((f) => [f.key, value])));
    setQualChecked(Object.fromEntries(parsed.qualifications.map((q) => [q.id, value])));
    setLeadChecked(Object.fromEntries(parsed.leadership.map((l) => [l.id, value])));
  };

  if (!open) return null;

  return (
    <div
      className="lg-crop-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Import profile details from a document"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && stage !== "processing") onClose();
      }}
    >
      <div className="lg-import-modal">
        <div className="lg-import-header">
          <div>
            <h2 className="lg-about-card-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Sparkles size={18} aria-hidden="true" />
              <span>Import from Document</span>
            </h2>
            {stage === "review" && (
              <p className="lg-import-sub">
                {fileName}
                {extraction ? ` · ${METHOD_LABEL[extraction.method]}` : ""}
                {extraction?.pageCount ? ` · ${extraction.pageCount} page(s)` : ""}
              </p>
            )}
          </div>
          <button
            type="button"
            className="lg-collapse-btn"
            onClick={onClose}
            aria-label="Close import dialog"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <input
          ref={inputRef}
          type="file"
          accept={SUPPORTED_DOCUMENT_ACCEPT}
          onChange={onPick}
          style={{ display: "none" }}
          aria-label="Choose a document"
        />

        {stage === "choose" && (
          <div className="lg-import-body">
            <div
              className={`lg-import-drop ${dragOver ? "is-over" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}
              onClick={() => inputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  inputRef.current?.click();
                }
              }}
            >
              <FileUp size={30} aria-hidden="true" />
              <strong>Drop a document here, or click to browse</strong>
              <span>
                Resume / CV, academic transcript or certificate · PDF, DOCX, image (PNG, JPG), TXT ·
                up to 15 MB
              </span>
            </div>
            <p className="lg-import-privacy">
              Your file is read entirely in your browser and is never uploaded. You will review every
              detected value before anything is added to your profile.
            </p>
          </div>
        )}

        {stage === "processing" && (
          <div className="lg-import-body lg-import-center" role="status" aria-live="polite">
            <div className="loading-spinner" />
            <strong>{progress?.message ?? "Working…"}</strong>
            {typeof progress?.fraction === "number" && (
              <div className="lg-import-progress" aria-hidden="true">
                <div
                  className="lg-import-progress-bar"
                  style={{ width: `${Math.round(progress.fraction * 100)}%` }}
                />
              </div>
            )}
            <span className="lg-import-sub">{fileName}</span>
          </div>
        )}

        {stage === "error" && (
          <div className="lg-import-body lg-import-center" role="alert">
            <AlertCircle size={30} color="#dc2626" aria-hidden="true" />
            <strong>Couldn&apos;t import this document</strong>
            <p className="lg-import-sub" style={{ maxWidth: 360 }}>
              {errorMsg}
            </p>
            <div className="lg-about-actions">
              <button type="button" className="lg-btn-secondary-glass" onClick={onClose}>
                Close
              </button>
              <button type="button" className="lg-btn-primary-gold" onClick={reset}>
                Try another file
              </button>
            </div>
          </div>
        )}

        {stage === "review" && parsed && (
          <>
            <div className="lg-import-body lg-import-scroll">
              <div className="lg-import-summary">
                <CheckCircle2 size={16} aria-hidden="true" />
                <span>
                  Detected {parsed.fields.length} field(s), {parsed.qualifications.length}{" "}
                  qualification(s) and {parsed.leadership.length} highlight(s). Review and untick
                  anything you don&apos;t want to apply.
                </span>
                <span className="lg-import-bulk">
                  <button type="button" onClick={() => setAll(true)}>
                    Select all
                  </button>
                  ·
                  <button type="button" onClick={() => setAll(false)}>
                    Clear
                  </button>
                </span>
              </div>

              {extraction?.warnings.map((w) => (
                <div key={w} className="lg-about-banner" role="note">
                  <span>{w}</span>
                </div>
              ))}

              {GROUPS.map((group) => {
                const rows = group.keys
                  .map((k) => fieldByKey.get(k))
                  .filter((f): f is ParsedField => Boolean(f));
                if (rows.length === 0) return null;
                return (
                  <section key={group.title} className="lg-import-group">
                    <h3 className="lg-import-group-title">{group.title}</h3>
                    {rows.map((f) => {
                      const current = currentValues[f.key];
                      const same = norm(current) === norm(values[f.key]);
                      const overwrites = Boolean(current) && !same && Boolean(checked[f.key]);
                      return (
                        <div key={f.key} className="lg-import-row">
                          <label className="lg-import-check">
                            <input
                              type="checkbox"
                              checked={Boolean(checked[f.key])}
                              onChange={(e) =>
                                setChecked((p) => ({ ...p, [f.key]: e.target.checked }))
                              }
                              aria-label={`Apply ${f.label}`}
                            />
                          </label>
                          <div className="lg-import-row-main">
                            <div className="lg-import-row-top">
                              <span className="lg-about-label">{f.label}</span>
                              <span className={`lg-conf lg-conf-${f.confidence}`}>
                                {CONFIDENCE_LABEL[f.confidence]}
                              </span>
                            </div>
                            <input
                              className="lg-about-input"
                              value={values[f.key] ?? ""}
                              onChange={(e) =>
                                setValues((p) => ({ ...p, [f.key]: e.target.value }))
                              }
                              aria-label={f.label}
                            />
                            <span className="lg-import-source" title={f.source}>
                              From: “{f.source}”
                            </span>
                            {same && <span className="lg-import-note">Already matches your profile</span>}
                            {overwrites && (
                              <span className="lg-import-note is-warn">
                                Will replace current value: {current}
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </section>
                );
              })}

              {parsed.qualifications.length > 0 && (
                <section className="lg-import-group">
                  <h3 className="lg-import-group-title">Academic Qualifications</h3>
                  {parsed.qualifications.map((q) => (
                    <label key={q.id} className="lg-import-row lg-import-row-clickable">
                      <input
                        type="checkbox"
                        checked={Boolean(qualChecked[q.id])}
                        onChange={(e) =>
                          setQualChecked((p) => ({ ...p, [q.id]: e.target.checked }))
                        }
                      />
                      <div className="lg-import-row-main">
                        <div className="lg-import-row-top">
                          <strong>{q.level}</strong>
                          <span className={`lg-qual-status-pill ${q.status === "Ongoing" ? "is-ongoing" : "is-completed"}`}>
                            {q.status}
                          </span>
                        </div>
                        <span className="lg-about-value">
                          {[q.program, q.institution, q.period, q.gradeOrCgpa && `Result: ${q.gradeOrCgpa}`]
                            .filter(Boolean)
                            .join(" · ") || "No further details detected"}
                        </span>
                        {q.subjects.length > 0 && (
                          <span className="lg-import-source">
                            {q.subjects.length} subject grade(s):{" "}
                            {q.subjects.map((s) => `${s.subject} ${s.grade}`).join(", ")}
                          </span>
                        )}
                      </div>
                    </label>
                  ))}
                </section>
              )}

              {parsed.leadership.length > 0 && (
                <section className="lg-import-group">
                  <h3 className="lg-import-group-title">Co-Curricular &amp; Leadership</h3>
                  {parsed.leadership.map((l) => (
                    <label key={l.id} className="lg-import-row lg-import-row-clickable">
                      <input
                        type="checkbox"
                        checked={Boolean(leadChecked[l.id])}
                        onChange={(e) =>
                          setLeadChecked((p) => ({ ...p, [l.id]: e.target.checked }))
                        }
                      />
                      <div className="lg-import-row-main">
                        <strong>{l.title}</strong>
                        <span className="lg-about-value">
                          {[l.organization, l.period].filter(Boolean).join(" · ") || "—"}
                        </span>
                        {l.formattedDetails && (
                          <span className="lg-import-source">{l.formattedDetails.split("\n")[0]}</span>
                        )}
                      </div>
                    </label>
                  ))}
                </section>
              )}

              <details className="lg-import-raw">
                <summary>
                  <FileText size={13} aria-hidden="true" /> View extracted text
                </summary>
                <pre>{extraction?.text}</pre>
              </details>
            </div>

            <div className="lg-import-footer">
              <button type="button" className="lg-btn-secondary-glass" onClick={reset}>
                Choose another file
              </button>
              <button
                type="button"
                className="lg-btn-primary-gold"
                disabled={selectedCount === 0}
                onClick={handleApply}
              >
                Apply {selectedCount} item{selectedCount === 1 ? "" : "s"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
