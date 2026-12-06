"""Unit tests for the PETRONAS Education Sponsorship Programme (PESP) spider."""

from __future__ import annotations

import json

from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline
from crawler.spiders.petronas import PetronasSpider
from scrapy.http import HtmlResponse, Request, Response
from scrapy.spidermiddlewares.httperror import HttpError
from tests.test_jpa import _make_text_pdf_bytes
from twisted.python.failure import Failure

PETRONAS_URL = "https://www.petronas.com/careers/students-graduates"
PESP_GUIDE_PDF = (
    "https://www.petronas.com/sites/default/files/uploads/PESP-Applicant-Guideline-2027.pdf"
)


def _html_response(body: str, url: str = PETRONAS_URL, status: int = 200) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        encoding="utf-8",
        request=Request(url=url),
    )


def test_petronas_isolates_sponsorship_fetches_pdfs_and_extracts_disciplines():
    spider = PetronasSpider()
    html = f"""
    <html>
      <head><title>Students &amp; Graduates | PETRONAS Global</title></head>
      <body>
        <header>
          <nav><a href="/sites/default/files/nav-brochure.pdf">Nav Brochure</a></nav>
        </header>
        <main>
          <h1>We Shape Tomorrow's Bright Minds</h1>
          <div class="paragraph--type--page-tabs-item">
            <div class="paragraph--type--inner-two-column">
              <h2></h2>
              <h2>Education Sponsorship (SPM Leavers)</h2>
              <p>
                A sponsorship programme for deserving SPM leavers to pursue tertiary education
                at Universiti Teknologi PETRONAS (UTP) and leading local and overseas universities.
              </p>
              <h3>Eligibility Criteria</h3>
              <p><strong>1. Outstanding Academic Achievements</strong></p>
              <ul>
                <li>Local Programme: Obtained minimum SPM 8A &amp; CEFR (B1)</li>
                <li>Overseas Programme: Obtained minimum SPM 4A+ &amp; 4A &amp; CEFR (C1)</li>
              </ul>
              <p>
                Download the <a href="{PESP_GUIDE_PDF}">Applicant Guideline</a> during intake.
              </p>
              <h3>Application Period</h3>
              <p>2027 intake opens in April 2027.</p>
            </div>
            <div class="JprivacySlide">
              <a href="javascript:void(0)">Explore our Disciplines</a>
            </div>
            <div class="JawardsSlideBodyOuter">
              <p>Chemical Engineering Learn More</p>
            </div>
            <div class="JgeneralPopupContainer">
              <h2>Chemical Engineering</h2>
              <p>Popup career path prose that should not bloat scholarship criteria.</p>
            </div>
            <div class="JgeneralPopupContainer">
              <h2>Software Engineering / Computer Science</h2>
              <p>Popup career path prose for software roles.</p>
            </div>
          </div>
          <div class="paragraph--type--page-tabs-item">
            <div class="paragraph--type--inner-two-column">
              <h2>Internship</h2>
              <p>Undergraduate mandatory industrial training placement.</p>
            </div>
          </div>
          <div class="paragraph--type--page-tabs-item">
            <div class="paragraph--type--inner-two-column">
              <h2>GEES</h2>
              <p>Graduate Employability Enhancement Scheme for unemployed graduates.</p>
            </div>
          </div>
          <div class="paragraph--type--page-tabs-item">
            <h4>PETRONAS and TVET</h4>
            <p>Institutional support under VISTA and VISTA i-plus.</p>
            <a href="/sites/default/files/VISTA-brochure.pdf">VISTA Brochure</a>
          </div>
        </main>
      </body>
    </html>
    """

    pdf_req = next(spider.parse(_html_response(html)))
    assert isinstance(pdf_req, Request)
    assert pdf_req.url == PESP_GUIDE_PDF

    pdf_v1 = _make_text_pdf_bytes("PESP 2027 Guideline: Certified SPM slip and MyKad required.")
    raw_v1 = next(
        spider._parse_pdf_attachment(
            Response(url=PESP_GUIDE_PDF, status=200, body=pdf_v1, request=pdf_req),
            **pdf_req.cb_kwargs,
        )
    )

    cleaner = ContentCleaningPipeline()
    cleaned = cleaner.process_item(raw_v1)
    json.dumps(dict(cleaned))
    assert cleaned["source_id"] == "src-yayasan-petronas"
    assert cleaned["source_url"] == PETRONAS_URL
    assert cleaned["retrieval_status"] == "success"
    assert cleaned["programme_id"] == "petronas-education-sponsorship-spm-leavers"
    assert cleaned["extracted_title"] == "PETRONAS Education Sponsorship (SPM Leavers)"
    assert cleaned["attachment_urls"] == [PESP_GUIDE_PDF]

    text = cleaned["extracted_text"]
    assert "Local Programme: Obtained minimum SPM 8A & CEFR (B1)" in text
    assert "Overseas Programme: Obtained minimum SPM 4A+ & 4A & CEFR (C1)" in text
    assert "PESP 2027 Guideline: Certified SPM slip and MyKad required." in text
    assert "Chemical Engineering" in text
    assert "Software Engineering / Computer Science" in text
    assert "Popup career path prose" not in text
    assert "Graduate Employability Enhancement Scheme" not in text
    assert "industrial training placement" not in text
    assert "VISTA i-plus" not in text

    # Changed PDF content at same URL updates content_hash
    pdf_req_v2 = next(spider.parse(_html_response(html)))
    pdf_v2 = _make_text_pdf_bytes("PESP 2027 Guideline Updated: Closing date 12 May 2027.")
    raw_v2 = next(
        spider._parse_pdf_attachment(
            Response(url=PESP_GUIDE_PDF, status=200, body=pdf_v2, request=pdf_req_v2),
            **pdf_req_v2.cb_kwargs,
        )
    )
    cleaned_v2 = cleaner.process_item(raw_v2)
    assert cleaned_v2["content_hash"] != cleaned["content_hash"]

    # PDF download failure preserves HTML and emits attachment warning
    pdf_req_err = next(spider.parse(_html_response(html)))
    err_resp = Response(url=PESP_GUIDE_PDF, status=503, body=b"Unavailable", request=pdf_req_err)
    failure = Failure(HttpError(err_resp, "HTTP 503"))
    failure.request = pdf_req_err
    cleaned_err = cleaner.process_item(next(spider._handle_pdf_error(failure)))
    assert cleaned_err["retrieval_status"] == "success"
    assert "Obtained minimum SPM 8A" in cleaned_err["extracted_text"]
    assert len(cleaned_err["attachment_warnings"]) == 1

    payload = BackendSyncPipeline().build_retrieval_payload(cleaned)
    assert payload["source_id"] == "src-yayasan-petronas"
    assert payload["programme_key"] == "petronas-education-sponsorship-spm-leavers"
    assert payload["attachment_urls"] == [PESP_GUIDE_PDF]


def test_petronas_section_fallback_excludes_shared_ancestor_and_rejects_non_scholarship_only():
    spider = PetronasSpider()
    cleaner = ContentCleaningPipeline()

    # PR #33 Finding #7: outer <section> wraps both sponsorship <article> and internship <article>.
    nested_html = """
    <html>
      <body>
        <main>
          <section class="programmes-wrapper">
            <article>
              <h2>Education Sponsorship (SPM Leavers)</h2>
              <p>Malaysian SPM leavers with minimum 8As and CEFR B1 for UTP and overseas study.</p>
            </article>
            <article>
              <h2>Internship</h2>
              <p>Mandatory university industrial placement for current undergraduates.</p>
            </article>
          </section>
        </main>
      </body>
    </html>
    """
    nested_items = [cleaner.process_item(i) for i in spider.parse(_html_response(nested_html))]
    assert len(nested_items) == 1
    assert nested_items[0]["programme_id"] == "petronas-education-sponsorship-spm-leavers"
    assert "minimum 8As" in nested_items[0]["extracted_text"]
    assert "industrial placement" not in nested_items[0]["extracted_text"]

    # PR #36: Sponsorship article containing two ordinary headed subsections must be kept
    subsectioned_html = """
    <html>
      <body>
        <main>
          <article>
            <h2>Education Sponsorship (SPM Leavers)</h2>
            <section>
              <h3>Eligibility Criteria</h3>
              <p>Malaysian SPM leavers with minimum 8As and CEFR B1.</p>
            </section>
            <section>
              <h3>Application Period</h3>
              <p>2027 intake opens in April 2027.</p>
            </section>
          </article>
        </main>
      </body>
    </html>
    """
    subsection_items = [
        cleaner.process_item(i) for i in spider.parse(_html_response(subsectioned_html))
    ]
    assert len(subsection_items) == 1
    assert subsection_items[0]["retrieval_status"] == "success"
    assert subsection_items[0]["programme_id"] == "petronas-education-sponsorship-spm-leavers"
    assert "minimum 8As" in subsection_items[0]["extracted_text"]
    assert "2027 intake opens in April 2027" in subsection_items[0]["extracted_text"]

    # PR #33 Finding #8: page with substantial Internship + GEES tabs but NO sponsorship section
    # must emit a parsing failure rather than ingesting non-scholarship text.
    non_scholarship_only = """
    <html>
      <head><title>Students &amp; Graduates | PETRONAS Global</title></head>
      <body>
        <main>
          <div class="paragraph--type--page-tabs-item">
            <div class="paragraph--type--inner-two-column">
              <h2>Internship</h2>
              <p>
                A dynamic platform designed to provide undergraduates experiential learning
                opportunities in the energy industry across PETRONAS operations.
              </p>
            </div>
          </div>
          <div class="paragraph--type--page-tabs-item">
            <div class="paragraph--type--inner-two-column">
              <h2>GEES</h2>
              <p>
                Graduate Employability Enhancement Scheme supporting unemployed Malaysian
                graduates with minimum CGPA 3.00.
              </p>
            </div>
          </div>
        </main>
      </body>
    </html>
    """
    failed_items = [
        cleaner.process_item(i) for i in spider.parse(_html_response(non_scholarship_only))
    ]
    assert len(failed_items) == 1
    assert failed_items[0]["retrieval_status"] == "failed"
    assert failed_items[0]["freshness"] == "uncertain"
    assert failed_items[0]["extracted_text"] == ""


def test_petronas_fallback_marks_empty_page_as_parsing_failure():
    spider = PetronasSpider()
    menu_only = """
    <html>
      <head><title>Students &amp; Graduates | PETRONAS Global</title></head>
      <body>
        <header><nav><a href="/">Home</a></nav></header>
        <main></main>
      </body>
    </html>
    """
    items = list(spider.parse(_html_response(menu_only)))
    assert len(items) == 1
    cleaned = ContentCleaningPipeline().process_item(items[0])
    assert cleaned["retrieval_status"] == "failed"
    assert cleaned["freshness"] == "uncertain"
