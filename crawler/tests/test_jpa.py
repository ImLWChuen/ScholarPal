"""Unit tests for the JPA Penajaan (eSila) spider and PDF attachment cleaning."""

from __future__ import annotations

import json

from scrapy.http import HtmlResponse, Request, Response
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

from crawler.pipelines import (
    _MAX_PDF_BYTES,
    BackendSyncPipeline,
    ContentCleaningPipeline,
    _extract_pdf_text,
)
from crawler.spiders.base_spider import extract_programme_id_from_url
from crawler.spiders.jpa import JpaSpider
from crawler.spiders.yayasan_khazanah import YayasanKhazanahSpider

JPA_ROOT = "https://penajaan.jpa.gov.my"
JPA_STUDENT_HUB = (
    "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/program-pelajar.html"
)
JPA_PPN_URL = (
    "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/"
    "program-pelajar/program-penajaan-nasional-ppn.html"
)
JPA_BYDPA_URL = (
    "https://penajaan.jpa.gov.my/info-penajaan/latihan-dalam-perkhidmatan-ldp/"
    "program-penjawat-awam/biasiswa-yang-di-pertuan-agong-bydpa.html"
)
JPA_PDF_URL = "https://penajaan.jpa.gov.my/images/PDF/garis-panduan-ppn-2027.pdf"
JPA_SCAN_PDF_URL = "https://penajaan.jpa.gov.my/images/PDF/scan-lampiran.pdf"


def _make_text_pdf_bytes(line: str) -> bytes:
    escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> "
            b"/MediaBox [0 0 612 792] /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            b"5 0 obj << /Length "
            + str(len(stream)).encode("ascii")
            + b" >> stream\n"
            + stream
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF".encode(
            "ascii"
        )
    )
    return bytes(out)


def _html_response(url: str, body: str, status: int = 200) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        encoding="utf-8",
        request=Request(url=url),
    )


def test_jpa_hub_and_pagination_discovery_deduplicates_programmes():
    spider = JpaSpider()
    root_html = f"""
    <html>
      <body>
        <a href="/info-penajaan/latihan-sebelum-perkhidmatan/program-pelajar.html">Pelajar</a>
        <a href="{JPA_PPN_URL}">PPN Direct</a>
      </body>
    </html>
    """
    db40_path = (
        "/info-penajaan/latihan-sebelum-perkhidmatan/program-pelajar/"
        "program-dermasiswa-b40-db40.html"
    )
    ldp_hub_path = "/info-penajaan/latihan-dalam-perkhidmatan-ldp/program-penjawat-awam.html"
    hlp_path = (
        "/info-penajaan/latihan-dalam-perkhidmatan-ldp/"
        "program-penjawat-awam/hadiah-latihan-persekutuan-hlp.html"
    )
    hub_page_1 = f"""
    <html>
      <body>
        <main>
          <a href="{JPA_PPN_URL}/">PPN Dup</a>
          <a href="{JPA_BYDPA_URL}">BYDPA</a>
          <a href="{ldp_hub_path}">Penjawat Awam Hub</a>
          <a href="{ldp_hub_path}?start=10">Penjawat Awam Page 2</a>
          <a href="{hlp_path}">HLP Civil Servants Only</a>
          <ul class="uk-pagination">
            <li><a href="{JPA_STUDENT_HUB}?start=10">2</a></li>
          </ul>
        </main>
      </body>
    </html>
    """
    hub_page_2 = f"""
    <html>
      <body>
        <main>
          <a href="{db40_path}">DB40</a>
        </main>
      </body>
    </html>
    """

    reqs_root = list(spider.parse(_html_response(JPA_ROOT, root_html)))
    assert [r.url for r in reqs_root] == [JPA_STUDENT_HUB, JPA_PPN_URL]

    reqs_p1 = list(spider.parse(_html_response(JPA_STUDENT_HUB, hub_page_1)))
    assert sorted(r.url for r in reqs_p1) == sorted(
        [
            f"{JPA_STUDENT_HUB}?start=10",
            JPA_BYDPA_URL,
        ]
    )

    reqs_p2 = list(spider.parse(_html_response(f"{JPA_STUDENT_HUB}?start=10", hub_page_2)))
    assert [r.url for r in reqs_p2] == [
        "https://penajaan.jpa.gov.my/info-penajaan/latihan-sebelum-perkhidmatan/"
        "program-pelajar/program-dermasiswa-b40-db40.html"
    ]


def test_jpa_detail_collects_main_pdfs_ignores_nav_pdfs_and_tracks_changes():
    spider = JpaSpider()
    detail_html = f"""
    <html>
      <head><title>Penajaan JPA - Program Penajaan Nasional (PPN)</title></head>
      <body>
        <header class="tm-header">
          <a href="https://docs.jpa.gov.my/docs/pelbagai/2022/BMIpedia.pdf">Nav PDF</a>
        </header>
        <div id="tm-main">
          <h1><span>Program Penajaan Nasional (PPN)</span></h1>
          <p>2027 intake open for Malaysian SPM leavers.</p>
          <ul>
            <li>Minimum 9A+ for Engineering and Science fields.</li>
          </ul>
          <a href="{JPA_PDF_URL}">Muat Turun Garis Panduan PPN 2027</a>
        </div>
      </body>
    </html>
    """

    pdf_req = next(spider.parse_programme(_html_response(JPA_PPN_URL, detail_html)))
    assert pdf_req.url == JPA_PDF_URL

    pdf_v1 = _make_text_pdf_bytes("Garis Panduan PPN 2027: Lampiran MyKad dan Slip SPM.")
    pdf_resp_v1 = Response(
        url=JPA_PDF_URL,
        status=200,
        body=pdf_v1,
        request=pdf_req,
    )
    item_v1 = next(spider._parse_pdf_attachment(pdf_resp_v1, **pdf_req.cb_kwargs))
    assert item_v1["programme_id"] == "program-penajaan-nasional-ppn"
    assert item_v1["extracted_title"] == "Program Penajaan Nasional (PPN)"
    assert item_v1["attachment_urls"] == [JPA_PDF_URL]

    cleaned_v1 = ContentCleaningPipeline().process_item(item_v1)
    # JSON export safety: no raw bytes remain on item
    json.dumps(dict(cleaned_v1))
    assert "Garis Panduan PPN 2027: Lampiran MyKad dan Slip SPM." in cleaned_v1["extracted_text"]
    assert len(cleaned_v1["source_documents"]) == 2
    pdf_doc = cleaned_v1["source_documents"][1]
    assert pdf_doc["source_type"] == "pdf_attachment"
    assert pdf_doc["url"] == JPA_PDF_URL
    pdf_body = cleaned_v1["extracted_text"][pdf_doc["char_start"] : pdf_doc["char_end"]]
    assert JPA_PDF_URL not in pdf_body
    assert "Garis Panduan PPN 2027: Lampiran MyKad dan Slip SPM." in pdf_body
    assert cleaned_v1["attachment_urls"] == [JPA_PDF_URL]
    assert "BMIpedia.pdf" not in cleaned_v1["extracted_text"]
    assert "attachment_warnings" not in cleaned_v1

    # Re-run with changed PDF text -> content_hash must change cleanly
    pdf_req_v2 = next(spider.parse_programme(_html_response(JPA_PPN_URL, detail_html)))
    pdf_v2 = _make_text_pdf_bytes("Garis Panduan PPN 2027 Dikemaskini: Tarikh Tutup 15 April 2027.")
    item_v2 = next(
        spider._parse_pdf_attachment(
            Response(url=JPA_PDF_URL, status=200, body=pdf_v2, request=pdf_req_v2),
            **pdf_req_v2.cb_kwargs,
        )
    )
    cleaned_v2 = ContentCleaningPipeline().process_item(item_v2)
    assert cleaned_v2["content_hash"] != cleaned_v1["content_hash"]


def test_jpa_unreadable_and_failed_pdfs_keep_html_and_flag_review():
    spider = JpaSpider()
    html = f"""
    <html>
      <body>
        <main id="tm-main">
          <h1>Biasiswa Yang Di-Pertuan Agong (BYDPA)</h1>
          <p>2027 intake for Master and PhD research candidates. Minimum CGPA 3.75.</p>
          <a href="{JPA_SCAN_PDF_URL}">Scanned Attachment</a>
          <a href="{JPA_PDF_URL}">Broken Link</a>
        </main>
      </body>
    </html>
    """
    req_scan = next(spider.parse_programme(_html_response(JPA_BYDPA_URL, html)))
    assert req_scan.url == JPA_SCAN_PDF_URL

    # Simulate corrupt/non-text PDF bytes on first attachment -> schedules second PDF
    corrupt_resp = Response(
        url=JPA_SCAN_PDF_URL,
        status=200,
        body=b"not-a-valid-pdf",
        request=req_scan,
    )
    req_broken = next(spider._parse_pdf_attachment(corrupt_resp, **req_scan.cb_kwargs))
    assert req_broken.url == JPA_PDF_URL

    # Simulate HTTP 404 on second PDF -> still yields item with HTML preserved and warnings attached
    err_resp = Response(url=JPA_PDF_URL, status=404, body=b"Not Found", request=req_broken)
    failure = Failure(HttpError(err_resp, "404 Not Found"))
    failure.request = req_broken
    final_item = next(spider._handle_pdf_error(failure))

    cleaned = ContentCleaningPipeline().process_item(final_item)
    assert cleaned["retrieval_status"] == "success"
    assert cleaned["freshness"] == "fresh"
    assert "Minimum CGPA 3.75" in cleaned["extracted_text"]
    assert cleaned["attachment_urls"] == [JPA_SCAN_PDF_URL, JPA_PDF_URL]
    assert len(cleaned["attachment_warnings"]) == 2
    assert "Attachment Review Notices" not in cleaned["extracted_text"]
    assert JPA_PDF_URL not in cleaned["extracted_text"]

    payload = BackendSyncPipeline().build_retrieval_payload(cleaned)
    assert payload["attachment_urls"] == [JPA_SCAN_PDF_URL, JPA_PDF_URL]
    assert len(payload["attachment_warnings"]) == 2


def test_pr30_major_fixes_container_scope_offdomain_host_and_readable_only_snapshot():
    # Major #7: Khazanah keeps .html suffix; JPA strips .html suffix
    khazanah_spider = YayasanKhazanahSpider()
    assert khazanah_spider._extract_programme_id("https://example.my/global.html") == "global.html"
    assert (
        extract_programme_id_from_url(JPA_PPN_URL, strip_html_ext=True)
        == "program-penajaan-nasional-ppn"
    )

    # Major #5: Main container with no anchors does NOT fall back to scanning header/nav PDFs
    spider = JpaSpider()
    no_links_main_html = """
    <html>
      <body>
        <header class="tm-header">
          <a href="https://docs.jpa.gov.my/docs/pelbagai/2022/BMIpedia.pdf">Nav PDF</a>
        </header>
        <main id="tm-main">
          <h1>Program Penajaan Nasional (PPN)</h1>
          <p>2027 intake open for Malaysian citizens with minimum 9A+ in SPM.</p>
        </main>
      </body>
    </html>
    """
    emitted = list(spider.parse_programme(_html_response(JPA_PPN_URL, no_links_main_html)))
    assert len(emitted) == 1
    assert emitted[0]["attachment_urls"] == []

    # Major #6: Off-domain PDF link rejected before scheduling; off-domain redirect blocked
    off_domain_pdf = "https://untrusted.example.com/Intake-2026.pdf"
    redirect_pdf = "https://penajaan.jpa.gov.my/redirect-to-external.pdf"
    allowed_sub_pdf = "https://docs.jpa.gov.my/docs/allowed-circular.pdf"
    mixed_html = f"""
    <html>
      <body>
        <main id="tm-main">
          <h1>Program Penajaan Nasional (PPN)</h1>
          <p>Eligibility: Malaysian citizens with strong SPM results.</p>
          <a href="{off_domain_pdf}">External PDF</a>
          <a href="{redirect_pdf}">Redirect PDF</a>
          <a href="{allowed_sub_pdf}">Allowed PDF</a>
        </main>
      </body>
    </html>
    """
    first_req = next(spider.parse_programme(_html_response(JPA_PPN_URL, mixed_html)))
    # External PDF was rejected without scheduling a Request; first request is redirect_pdf
    assert first_req.url == redirect_pdf
    assert first_req.meta["dont_redirect"] is True

    # 302 redirect to an untrusted host -> blocked before download, moves to allowed_sub_pdf
    redir_resp = Response(
        url=redirect_pdf,
        status=302,
        headers={b"Location": b"https://evil.example.org/payload.pdf"},
        body=b"",
        request=first_req,
    )
    second_req = next(spider._parse_pdf_attachment(redir_resp, **first_req.cb_kwargs))
    assert second_req.url == allowed_sub_pdf

    # Allowed host redirects to another allowed host -> followed cleanly
    ok_redir = Response(
        url=allowed_sub_pdf,
        status=302,
        headers={b"Location": b"https://penajaan.jpa.gov.my/docs/final.pdf"},
        body=b"",
        request=second_req,
    )
    followed_req = next(spider._parse_pdf_attachment(ok_redir, **second_req.cb_kwargs))
    assert followed_req.url == "https://penajaan.jpa.gov.my/docs/final.pdf"

    ok_pdf = _make_text_pdf_bytes("Document checklist: Certified copy of MyKad and SPM slip.")
    final_item = next(
        spider._parse_pdf_attachment(
            Response(url=followed_req.url, status=200, body=ok_pdf, request=followed_req),
            **followed_req.cb_kwargs,
        )
    )
    cleaned_mixed = ContentCleaningPipeline().process_item(final_item)
    assert "Intake-2026" not in cleaned_mixed["extracted_text"]
    assert "Blocked off-domain" not in cleaned_mixed["extracted_text"]
    assert any("Blocked off-domain PDF host" in w for w in cleaned_mixed["attachment_warnings"])
    assert any("Blocked off-domain PDF redirect" in w for w in cleaned_mixed["attachment_warnings"])

    # Major #2: Short HTML (<25 chars) is preserved when a readable PDF makes snapshot usable
    short_html_item = {
        "source_id": "src-jpa-penajaan",
        "source_url": JPA_PPN_URL,
        "provider_name": "JPA Penajaan (eSila)",
        "raw_html": "<html><body><main><p>2027 intake is open.</p></main></body></html>",
        "attachments": [
            {
                "url": allowed_sub_pdf,
                "raw_bytes": ok_pdf,
                "http_status": 200,
                "error": None,
            }
        ],
        "retrieval_status": "success",
    }
    cleaned_short = ContentCleaningPipeline().process_item(short_html_item)
    assert cleaned_short["retrieval_status"] == "success"
    assert "2027 intake is open." in cleaned_short["extracted_text"]
    assert "Document checklist: Certified copy of MyKad" in cleaned_short["extracted_text"]

    # Major #3 & #4: Different download errors on the same PDF do NOT change extracted_text/hash
    item_err_404 = {
        "source_id": "src-jpa-penajaan",
        "source_url": JPA_PPN_URL,
        "raw_html": (
            "<html><body><main><p>Malaysian citizens with minimum 9A+ in SPM are eligible."
            "</p></main></body></html>"
        ),
        "attachments": [
            {
                "url": "https://penajaan.jpa.gov.my/files/Intake-2026.pdf",
                "raw_bytes": b"",
                "http_status": 404,
                "error": "HTTP 404 error",
            }
        ],
        "retrieval_status": "success",
    }
    item_err_timeout = {
        **item_err_404,
        "attachments": [
            {
                "url": "https://penajaan.jpa.gov.my/files/Intake-2026.pdf",
                "raw_bytes": b"",
                "http_status": None,
                "error": "TimeoutError: connection timed out",
            }
        ],
    }
    cleaned_404 = ContentCleaningPipeline().process_item(item_err_404)
    cleaned_timeout = ContentCleaningPipeline().process_item(item_err_timeout)
    assert cleaned_404["extracted_text"] == cleaned_timeout["extracted_text"]
    assert cleaned_404["content_hash"] == cleaned_timeout["content_hash"]
    assert "Intake-2026" not in cleaned_404["extracted_text"]
    assert cleaned_404["attachment_warnings"] != cleaned_timeout["attachment_warnings"]

    # Short selectable PDF text (<15 chars) is preserved without false scanned-PDF warning
    short_pdf = _make_text_pdf_bytes("Intake: 2027")
    short_pdf_item = {
        "source_id": "src-jpa-penajaan",
        "source_url": JPA_PPN_URL,
        "raw_html": (
            "<html><body><main><p>Malaysian citizens with minimum 9A+ in SPM are eligible."
            "</p></main></body></html>"
        ),
        "attachments": [
            {
                "url": allowed_sub_pdf,
                "raw_bytes": short_pdf,
                "http_status": 200,
                "error": None,
            }
        ],
        "retrieval_status": "success",
    }
    cleaned_short_pdf = ContentCleaningPipeline().process_item(short_pdf_item)
    assert "Intake: 2027" in cleaned_short_pdf["extracted_text"]
    assert "attachment_warnings" not in cleaned_short_pdf

    # Oversized PDF bytes are rejected cleanly before parsing
    oversized_text, oversized_warn = _extract_pdf_text(b"x" * (_MAX_PDF_BYTES + 1))
    assert oversized_text is None
    assert oversized_warn is not None
    assert "maximum size limit" in oversized_warn
