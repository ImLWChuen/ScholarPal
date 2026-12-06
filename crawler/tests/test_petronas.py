"""Unit tests for the PETRONAS Education Sponsorship Programme (PESP) spider."""

from __future__ import annotations

import json

from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline
from crawler.spiders.petronas import PetronasSpider
from scrapy.http import HtmlResponse, Request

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


def test_petronas_isolates_education_sponsorship_and_extracts_disciplines():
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

    raw_items = list(spider.parse(_html_response(html)))
    assert len(raw_items) == 1

    cleaned = ContentCleaningPipeline().process_item(raw_items[0])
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
    assert "Chemical Engineering" in text
    assert "Software Engineering / Computer Science" in text
    assert "Popup career path prose" not in text
    assert "Graduate Employability Enhancement Scheme" not in text
    assert "industrial training placement" not in text
    assert "VISTA i-plus" not in text

    payload = BackendSyncPipeline().build_retrieval_payload(cleaned)
    assert payload["source_id"] == "src-yayasan-petronas"
    assert payload["programme_key"] == "petronas-education-sponsorship-spm-leavers"
    assert payload["attachment_urls"] == [PESP_GUIDE_PDF]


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
