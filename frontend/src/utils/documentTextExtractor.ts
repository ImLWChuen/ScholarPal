/**
 * Browser-side document text extraction.
 *
 * Supported inputs:
 *  - PDF (text layer via pdf.js; automatic OCR fallback for scanned PDFs)
 *  - DOCX (via mammoth)
 *  - Images PNG/JPG/WebP/BMP (OCR via tesseract.js)
 *  - TXT / MD / CSV / JSON / RTF / HTML
 *
 * Heavy libraries are loaded lazily so they never affect initial page load.
 * All processing happens locally in the browser; the document is never uploaded.
 */

export type ExtractionMethod = "plain-text" | "pdf-text" | "pdf-ocr" | "docx" | "image-ocr";

export interface ExtractionProgress {
  stage: "reading" | "parsing" | "ocr" | "done";
  message: string;
  /** 0..1 when determinable */
  fraction?: number;
}

export interface ExtractionResult {
  text: string;
  method: ExtractionMethod;
  pageCount?: number;
  warnings: string[];
}

export class DocumentExtractionError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DocumentExtractionError";
  }
}

export const MAX_DOCUMENT_BYTES = 15 * 1024 * 1024;
export const SUPPORTED_DOCUMENT_ACCEPT =
  ".pdf,.docx,.txt,.md,.rtf,.html,.htm,.csv,.json,.png,.jpg,.jpeg,.webp,.bmp";

type ProgressFn = (p: ExtractionProgress) => void;

const PLAIN_EXT = [".txt", ".md", ".csv", ".json", ".rtf", ".html", ".htm"];
const IMAGE_EXT = [".png", ".jpg", ".jpeg", ".webp", ".bmp"];

function extOf(name: string): string {
  const i = name.lastIndexOf(".");
  return i >= 0 ? name.slice(i).toLowerCase() : "";
}

export function normalizeExtractedText(raw: string): string {
  return raw
    .replace(/\u00a0/g, " ")
    .replace(/[\u2022\u25cf\u25aa\u25e6\u2023\u2043]/g, "\u2022")
    .replace(/\r\n?/g, "\n")
    .replace(/[ \t]+/g, " ")
    .replace(/ ?\n ?/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function stripMarkup(raw: string, ext: string): string {
  if (ext === ".html" || ext === ".htm") {
    return raw
      .replace(/<(script|style)[\s\S]*?<\/\1>/gi, " ")
      .replace(/<br\s*\/?>|<\/(p|div|li|h[1-6]|tr)>/gi, "\n")
      .replace(/<[^>]+>/g, " ")
      .replace(/&nbsp;/g, " ")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">");
  }
  if (ext === ".rtf") {
    return raw
      .replace(/\\par[d]?/g, "\n")
      .replace(/\\'[0-9a-f]{2}/gi, " ")
      .replace(/\{\\\*[^{}]*\}/g, " ")
      .replace(/\\[a-z]+-?\d* ?/gi, " ")
      .replace(/[{}]/g, "");
  }
  return raw;
}

async function extractPdfText(
  file: File,
  onProgress: ProgressFn
): Promise<{ text: string; pageCount: number }> {
  const pdfjs = await import("pdfjs-dist");
  const workerModule = await import("pdfjs-dist/build/pdf.worker.min.mjs?url");
  pdfjs.GlobalWorkerOptions.workerSrc = workerModule.default;

  const data = new Uint8Array(await file.arrayBuffer());
  let pdf;
  try {
    pdf = await pdfjs.getDocument({ data }).promise;
  } catch (err) {
    const msg = err instanceof Error ? err.message : "";
    if (/password/i.test(msg)) {
      throw new DocumentExtractionError(
        "This PDF is password-protected. Remove the password and try again."
      );
    }
    throw new DocumentExtractionError("This PDF could not be read. The file may be corrupted.");
  }

  const pages: string[] = [];
  for (let n = 1; n <= pdf.numPages; n += 1) {
    onProgress({
      stage: "parsing",
      message: `Reading PDF page ${n} of ${pdf.numPages}`,
      fraction: n / pdf.numPages,
    });
    const page = await pdf.getPage(n);
    const content = await page.getTextContent();

    // Rebuild visual lines by grouping text items on the same baseline (y).
    const lines: { y: number; parts: { x: number; str: string }[] }[] = [];
    for (const item of content.items) {
      if (!("str" in item) || !item.str.trim()) continue;
      const x = item.transform[4] as number;
      const y = item.transform[5] as number;
      const line = lines.find((l) => Math.abs(l.y - y) < 3);
      if (line) line.parts.push({ x, str: item.str });
      else lines.push({ y, parts: [{ x, str: item.str }] });
    }
    lines.sort((a, b) => b.y - a.y);
    pages.push(
      lines
        .map((l) =>
          l.parts
            .sort((a, b) => a.x - b.x)
            .map((p) => p.str)
            .join(" ")
        )
        .join("\n")
    );
  }
  return { text: pages.join("\n\n"), pageCount: pdf.numPages };
}

async function ocrImageSource(
  source: File | Blob | HTMLCanvasElement,
  onProgress: ProgressFn,
  label: string
): Promise<string> {
  const { createWorker } = await import("tesseract.js");
  const worker = await createWorker("eng", 1, {
    logger: (m: { status: string; progress: number }) => {
      if (m.status === "recognizing text") {
        onProgress({
          stage: "ocr",
          message: `${label}: recognizing text (${Math.round(m.progress * 100)}%)`,
          fraction: m.progress,
        });
      } else {
        onProgress({ stage: "ocr", message: `${label}: preparing OCR engine…` });
      }
    },
  });
  try {
    const { data } = await worker.recognize(source);
    return data.text;
  } finally {
    await worker.terminate();
  }
}

async function ocrPdfPages(file: File, onProgress: ProgressFn): Promise<string> {
  const pdfjs = await import("pdfjs-dist");
  const workerModule = await import("pdfjs-dist/build/pdf.worker.min.mjs?url");
  pdfjs.GlobalWorkerOptions.workerSrc = workerModule.default;
  const pdf = await pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;

  const maxPages = Math.min(pdf.numPages, 4);
  const out: string[] = [];
  for (let n = 1; n <= maxPages; n += 1) {
    const page = await pdf.getPage(n);
    const viewport = page.getViewport({ scale: 2 });
    const canvas = document.createElement("canvas");
    canvas.width = viewport.width;
    canvas.height = viewport.height;
    const ctx = canvas.getContext("2d");
    if (!ctx) continue;
    await page.render({ canvasContext: ctx, viewport, canvas }).promise;
    out.push(await ocrImageSource(canvas, onProgress, `Page ${n}/${maxPages}`));
  }
  return out.join("\n\n");
}

async function extractDocxText(file: File): Promise<string> {
  const mammoth = await import("mammoth");
  try {
    const result = await mammoth.extractRawText({ arrayBuffer: await file.arrayBuffer() });
    return result.value;
  } catch {
    throw new DocumentExtractionError(
      "This DOCX file could not be read. Re-save it as .docx or export it to PDF."
    );
  }
}

export async function extractTextFromDocument(
  file: File,
  onProgress: ProgressFn = () => {}
): Promise<ExtractionResult> {
  if (file.size === 0) {
    throw new DocumentExtractionError("The selected file is empty.");
  }
  if (file.size > MAX_DOCUMENT_BYTES) {
    throw new DocumentExtractionError(
      `The file is too large (${(file.size / 1024 / 1024).toFixed(1)} MB). The maximum is 15 MB.`
    );
  }

  const ext = extOf(file.name);
  const warnings: string[] = [];
  onProgress({ stage: "reading", message: `Reading ${file.name}…` });

  if (ext === ".doc") {
    throw new DocumentExtractionError(
      "Legacy .doc files are not supported. Save the file as .docx or PDF and try again."
    );
  }

  if (PLAIN_EXT.includes(ext) || file.type.startsWith("text/")) {
    const raw = stripMarkup(await file.text(), ext);
    return { text: normalizeExtractedText(raw), method: "plain-text", warnings };
  }

  if (ext === ".pdf" || file.type === "application/pdf") {
    const { text, pageCount } = await extractPdfText(file, onProgress);
    const normalized = normalizeExtractedText(text);
    if (normalized.replace(/\s/g, "").length >= 80) {
      return { text: normalized, method: "pdf-text", pageCount, warnings };
    }
    warnings.push("No selectable text found; used OCR on the first pages (scanned PDF).");
    const ocr = normalizeExtractedText(await ocrPdfPages(file, onProgress));
    return { text: ocr, method: "pdf-ocr", pageCount, warnings };
  }

  if (ext === ".docx") {
    onProgress({ stage: "parsing", message: "Reading Word document…" });
    const text = normalizeExtractedText(await extractDocxText(file));
    return { text, method: "docx", warnings };
  }

  if (IMAGE_EXT.includes(ext) || file.type.startsWith("image/")) {
    warnings.push("Text was recognized with OCR; please double-check each value.");
    const text = normalizeExtractedText(await ocrImageSource(file, onProgress, "Image"));
    return { text, method: "image-ocr", warnings };
  }

  throw new DocumentExtractionError(
    `Unsupported file type "${ext || file.type || "unknown"}". Upload a PDF, DOCX, image, or text file.`
  );
}
