import { describe, expect, it } from "vitest";
import { sanitizeExternalPortalUrl } from "./scholarshipCoverage";

const sourceModules = import.meta.glob<string>("../**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
});

describe("External link sanitization hygiene (Phase 3)", () => {
  it("blocks javascript:, data:, vbscript:, file:, and malformed URLs", () => {
    expect(sanitizeExternalPortalUrl("javascript:alert(1)")).toBeNull();
    expect(sanitizeExternalPortalUrl("  JAVASCRIPT:alert(document.cookie) ")).toBeNull();
    expect(sanitizeExternalPortalUrl("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(sanitizeExternalPortalUrl("vbscript:msgbox(1)")).toBeNull();
    expect(sanitizeExternalPortalUrl("file:///etc/passwd")).toBeNull();
    expect(sanitizeExternalPortalUrl("ftp://example.org/file.pdf")).toBeNull();
    expect(sanitizeExternalPortalUrl("")).toBeNull();
    expect(sanitizeExternalPortalUrl("   ")).toBeNull();
    expect(sanitizeExternalPortalUrl(null)).toBeNull();
    expect(sanitizeExternalPortalUrl(undefined)).toBeNull();
  });

  it("allows clean https:// and http:// portal URLs and trims surrounding whitespace", () => {
    expect(
      sanitizeExternalPortalUrl("  https://www.yayasankhazanah.com.my/scholarship-programmes  ")
    ).toBe("https://www.yayasankhazanah.com.my/scholarship-programmes");
    expect(sanitizeExternalPortalUrl("http://penajaan.jpa.gov.my/ppn")).toBe(
      "http://penajaan.jpa.gov.my/ppn"
    );
  });

  it('enforces rel="noopener noreferrer" on every target="_blank" link in src/', () => {
    const missingRel: string[] = [];
    const anchorTagRe = /<a\b[^>]*target="_blank"[^>]*>/g;
    let totalChecked = 0;

    for (const [filePath, content] of Object.entries(sourceModules)) {
      if (filePath.endsWith(".test.tsx")) continue;
      const matches = content.match(anchorTagRe) ?? [];
      for (const tag of matches) {
        totalChecked += 1;
        if (!/rel="noopener noreferrer"/.test(tag)) {
          missingRel.push(`${filePath}: ${tag}`);
        }
      }
    }

    expect(totalChecked).toBeGreaterThan(0);
    expect(missingRel).toEqual([]);
  });
});
