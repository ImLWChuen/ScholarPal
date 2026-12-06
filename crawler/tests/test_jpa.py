"""Unit tests for the JPA Penajaan (eSila) spider and PDF attachment cleaning."""

from __future__ import annotations

import json

from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline
from crawler.spiders.jpa import JpaSpider
from scrapy.http import HtmlResponse, Request, Response
from scrapy.spidermiddlewares.httperror import HttpError
from twisted.python.failure import Failure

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
    hub_page_1 = f"""
    <html>
      <body>
        <main>
          <a href="{JPA_PPN_URL}/">PPN Dup</a>
          <a href="{JPA_BYDPA_URL}">BYDPA</a>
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
    assert JPA_PDF_URL in cleaned_v1["extracted_text"]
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
    assert "Attachment Review Notices" in cleaned["extracted_text"]

    payload = BackendSyncPipeline().build_retrieval_payload(cleaned)
    assert payload["attachment_urls"] == [JPA_SCAN_PDF_URL, JPA_PDF_URL]
    assert len(payload["attachment_warnings"]) == 2
