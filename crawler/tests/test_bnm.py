"""Unit tests for the Bank Negara Malaysia (BNM) shared-page scholarship spider."""

from __future__ import annotations

import json

from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline
from crawler.spiders.bnm import BnmSpider
from scrapy.http import HtmlResponse, Request, Response
from scrapy.spidermiddlewares.httperror import HttpError
from tests.test_jpa import _make_text_pdf_bytes
from twisted.python.failure import Failure

BNM_URL = "https://www.bnm.gov.my/careers/scholarships"
BNM_COLLEGES_PDF = "https://www.bnm.gov.my/media/4aebncwu/list-of-approved-colleges.pdf"
BNM_UNIS_PDF = (
    "https://www.bnm.gov.my/media/qygnug1b/approved_universities_for_academic_year_2026.pdf"
)


def _html_response(body: str, url: str = BNM_URL, status: int = 200) -> HtmlResponse:
    return HtmlResponse(
        url=url,
        status=status,
        body=body.encode("utf-8"),
        encoding="utf-8",
        request=Request(url=url),
    )


def _resolve_spider_outputs(
    spider: BnmSpider,
    outputs: list[object],
    pdf_bodies: dict[str, bytes | int],
) -> list[dict]:
    """Drive any yielded PDF Requests using mock bytes or HTTP error statuses."""
    items: list[dict] = []
    queue = list(outputs)
    while queue:
        entry = queue.pop(0)
        if isinstance(entry, Request):
            mock_val = pdf_bodies[entry.url]
            if isinstance(mock_val, int):
                err_resp = Response(url=entry.url, status=mock_val, body=b"Error", request=entry)
                failure = Failure(HttpError(err_resp, f"HTTP {mock_val}"))
                failure.request = entry
                queue = list(spider._handle_pdf_error(failure)) + queue
            else:
                pdf_resp = Response(url=entry.url, status=200, body=mock_val, request=entry)
                queue = list(spider._parse_pdf_attachment(pdf_resp, **entry.cb_kwargs)) + queue
        else:
            items.append(entry)
    return items


def _sample_bnm_html(*, undergrad_heading: str) -> str:
    return f"""
    <html>
      <head><title>Scholarships | Bank Negara Malaysia</title></head>
      <body>
        <header><nav><a href="/media/nav.pdf">Nav PDF</a></nav></header>
        <main id="swup">
          <section><h1>Scholarships</h1></section>
          <div class="container">
            <div class="umb-block-grid">
              <div
                class="umb-block-grid__layout-item"
                data-content-element-type-alias="richtextBlock"
              >
                <p>
                  Bank Negara Malaysia (BNM) supports Malaysian talents in Economics, Accounting
                  and Finance, Actuarial Science, Mathematics, Statistics, Data Science, Computer
                  Science and Law.
                </p>
              </div>
              <div
                class="umb-block-grid__layout-item"
                data-content-element-type-alias="richtextBlock"
              >
                <p>BNM offers two types of scholarship programmes:</p>
              </div>
              <div
                class="umb-block-grid__layout-item"
                data-content-element-type-alias="tabsContentCardBlock"
              >
                <button class="js-tab-trigger" data-tab-index="0" type="button">
                  <span data-tab-label="">Kijang Pre-University Scholarship</span>
                  <span data-tab-inline-content="">Inline mobile duplicate body</span>
                </button>
                <button class="js-tab-trigger" data-tab-index="1" type="button">
                  <span data-tab-label="">{undergrad_heading}</span>
                  <span data-tab-inline-content="">Inline mobile duplicate body</span>
                </button>
                <div data-tab-panel="0">
                  <div class="text-h3">Kijang Pre-University Scholarship</div>
                  <div class="prose">
                    <p><strong>Eligibility Criteria</strong></p>
                    <ol>
                      <li>
                        <p>
                          A minimum of 8As (A+ and A only) obtained in the recent SPM along with
                          CEFR.
                        </p>
                      </li>
                      <li>
                        <p>Malaysian citizen and not exceeding 19 years of age on 1 July 2026.</p>
                      </li>
                    </ol>
                    <p>
                      Study at approved
                      <a href="/media/4aebncwu/list-of-approved-colleges.pdf">
                        pre-university colleges
                      </a>.
                    </p>
                  </div>
                </div>
                <div data-tab-panel="1" class="hidden">
                  <div class="text-h3">{undergrad_heading}</div>
                  <div class="prose">
                    <p>
                      Open for
                      <a href="/media/qygnug1b/approved_universities_for_academic_year_2026.pdf">
                        approved universities
                      </a>.
                    </p>
                    <p><strong>Eligibility Criteria</strong></p>
                    <ol>
                      <li>
                        <p>Minimum qualifying result:</p>
                        <ul>
                          <li><p>A-Level: Minimum of 3As</p></li>
                          <li>
                            <p>
                              STPM / Diploma / Matriculation / Foundation: Minimum CGPA of 3.50
                            </p>
                          </li>
                        </ul>
                      </li>
                      <li>
                        <p>Malaysian citizen and not exceeding 22 years of age on 1 July 2026.</p>
                      </li>
                    </ol>
                  </div>
                </div>
              </div>
              <div
                class="umb-block-grid__layout-item"
                data-content-element-type-alias="sectionBlock"
              >
                <h2>Scholarship FAQs</h2>
                <p>Undergraduate-specific FAQ note should not leak into Pre-University.</p>
              </div>
            </div>
          </div>
        </main>
      </body>
    </html>
    """


def test_bnm_splits_shared_page_fetches_scoped_pdfs_and_tracks_pdf_changes():
    spider = BnmSpider()
    html = _sample_bnm_html(
        undergrad_heading="Kijang Undergraduate Scholarship (Apply Now) 17 April - 26 April 2026"
    )
    pdf_map_v1 = {
        BNM_COLLEGES_PDF: _make_text_pdf_bytes("Approved Colleges: Kolej Yayasan UEM, Sunway."),
        BNM_UNIS_PDF: _make_text_pdf_bytes("Approved Universities 2026: Oxford, Cambridge, UM."),
    }
    outputs_v1 = list(spider.parse(_html_response(html)))
    assert len(outputs_v1) == 2
    assert all(isinstance(req, Request) for req in outputs_v1)

    raw_items = _resolve_spider_outputs(spider, outputs_v1, pdf_map_v1)
    assert len(raw_items) == 2

    cleaner = ContentCleaningPipeline()
    syncer = BackendSyncPipeline()
    cleaned = [cleaner.process_item(item) for item in raw_items]
    for item in cleaned:
        json.dumps(dict(item))
        assert item["source_id"] == "src-bank-negara-malaysia"
        assert item["source_url"] == BNM_URL
        assert item["retrieval_status"] == "success"

    pre_u, undergrad = cleaned
    assert pre_u["programme_id"] == "kijang-pre-university-scholarship"
    assert pre_u["extracted_title"] == "Kijang Pre-University Scholarship"
    assert pre_u["attachment_urls"] == [BNM_COLLEGES_PDF]
    assert "8As (A+ and A only)" in pre_u["extracted_text"]
    assert "Approved Colleges: Kolej Yayasan UEM, Sunway." in pre_u["extracted_text"]
    assert "Approved Universities 2026" not in pre_u["extracted_text"]
    assert "Economics, Accounting and Finance" in pre_u["extracted_text"]
    assert "A-Level: Minimum of 3As" not in pre_u["extracted_text"]
    assert "Undergraduate-specific FAQ note" not in pre_u["extracted_text"]

    assert undergrad["programme_id"] == "kijang-undergraduate-scholarship"
    assert undergrad["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert undergrad["attachment_urls"] == [BNM_UNIS_PDF]
    assert "17 April - 26 April 2026" in undergrad["extracted_text"]
    assert "Approved Universities 2026: Oxford, Cambridge, UM." in undergrad["extracted_text"]
    assert "Approved Colleges" not in undergrad["extracted_text"]
    assert "A-Level: Minimum of 3As" in undergrad["extracted_text"]
    assert "Minimum CGPA of 3.50" in undergrad["extracted_text"]
    assert "8As (A+ and A only)" not in undergrad["extracted_text"]

    assert pre_u["content_hash"] != undergrad["content_hash"]

    # When linked PDF content changes at the same URL while HTML stays unchanged, hash changes
    pdf_map_v2 = {
        **pdf_map_v1,
        BNM_UNIS_PDF: _make_text_pdf_bytes("Approved Universities 2026 Revised: Oxford, LSE, MIT."),
    }
    raw_items_v2 = _resolve_spider_outputs(
        spider, list(spider.parse(_html_response(html))), pdf_map_v2
    )
    cleaned_v2 = [cleaner.process_item(item) for item in raw_items_v2]
    assert cleaned_v2[0]["content_hash"] == pre_u["content_hash"]
    assert cleaned_v2[1]["content_hash"] != undergrad["content_hash"]

    # Download failure preserves HTML and emits attachment warning
    raw_items_err = _resolve_spider_outputs(
        spider,
        list(spider.parse(_html_response(html))),
        {BNM_COLLEGES_PDF: 404, BNM_UNIS_PDF: pdf_map_v1[BNM_UNIS_PDF]},
    )
    cleaned_err = cleaner.process_item(raw_items_err[0])
    assert cleaned_err["retrieval_status"] == "success"
    assert "8As (A+ and A only)" in cleaned_err["extracted_text"]
    assert len(cleaned_err["attachment_warnings"]) == 1
    assert "404" in cleaned_err["attachment_warnings"][0]

    pre_u_payload = syncer.build_retrieval_payload(pre_u)
    undergrad_payload = syncer.build_retrieval_payload(undergrad)
    assert pre_u_payload["programme_key"] == "kijang-pre-university-scholarship"
    assert undergrad_payload["programme_key"] == "kijang-undergraduate-scholarship"
    assert pre_u_payload["url"] == BNM_URL
    assert undergrad_payload["url"] == BNM_URL
    assert pre_u_payload["idempotency_key"] != undergrad_payload["idempotency_key"]


def test_bnm_keeps_stable_programme_id_across_cycle_date_updates():
    spider = BnmSpider()
    cleaner = ContentCleaningPipeline()
    pdf_map = {
        BNM_COLLEGES_PDF: _make_text_pdf_bytes("Approved Colleges list."),
        BNM_UNIS_PDF: _make_text_pdf_bytes("Approved Universities list."),
    }

    def _run(heading: str) -> list[dict]:
        raw = _resolve_spider_outputs(
            spider,
            list(spider.parse(_html_response(_sample_bnm_html(undergrad_heading=heading)))),
            pdf_map,
        )
        return [cleaner.process_item(i) for i in raw]

    items_2026 = _run("Kijang Undergraduate Scholarship (Apply Now) 17 April - 26 April 2026")
    items_2027 = _run(
        "Kijang Undergraduate Scholarship (Applications Open) 15 April - 25 April 2027"
    )
    items_closed = _run("Kijang Undergraduate Scholarship (Closed)")

    assert items_2026[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_2027[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_closed[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_2026[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_2027[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_closed[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_2026[1]["content_hash"] != items_2027[1]["content_hash"]
    assert "15 April - 25 April 2027" in items_2027[1]["extracted_text"]


def test_bnm_prefers_trigger_title_over_subsection_heading_and_preserves_non_prose_div_panel():
    spider = BnmSpider()
    cleaner = ContentCleaningPipeline()

    # PR #33 Finding #4: panels starting with "<h3>Eligibility Criteria</h3>" must take
    # programme titles from their tab triggers instead of colliding on "eligibility-criteria".
    subsection_html = """
    <html>
      <body>
        <main>
          <ul role="tablist">
            <li>
              <button role="tab" aria-controls="tab-preu">Kijang Pre-University Scholarship</button>
            </li>
            <li>
              <button role="tab" aria-controls="tab-ug">Kijang Undergraduate Scholarship</button>
            </li>
          </ul>
          <div id="tab-preu" role="tabpanel">
            <h3>Eligibility Criteria</h3>
            <p>Minimum 8As in SPM and Malaysian citizen under 19 years of age.</p>
          </div>
          <div id="tab-ug" role="tabpanel">
            <h3>Eligibility Criteria</h3>
            <p>Minimum CGPA 3.50 and Malaysian citizen under 22 years of age.</p>
          </div>
        </main>
      </body>
    </html>
    """
    sub_items = [cleaner.process_item(i) for i in spider.parse(_html_response(subsection_html))]
    assert len(sub_items) == 2
    assert sub_items[0]["programme_id"] == "kijang-pre-university-scholarship"
    assert sub_items[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert "Minimum 8As in SPM" in sub_items[0]["extracted_text"]
    assert "Minimum CGPA 3.50" in sub_items[1]["extracted_text"]

    # PR #33 Finding #5: div panel with <div class="text-h3"> and NO .prose removes only the
    # heading div, preserving the panel and its eligibility content.
    no_prose_html = """
    <html>
      <body>
        <main>
          <div data-tab-panel="0">
            <div class="text-h3">Kijang Postgraduate Scholarship</div>
            <p>Malaysian citizens with First Class Honours degree for Master's or PhD studies.</p>
          </div>
        </main>
      </body>
    </html>
    """
    no_prose_items = [cleaner.process_item(i) for i in spider.parse(_html_response(no_prose_html))]
    assert len(no_prose_items) == 1
    assert no_prose_items[0]["programme_id"] == "kijang-postgraduate-scholarship"
    assert "First Class Honours degree" in no_prose_items[0]["extracted_text"]


def test_bnm_fallback_when_no_tabs_present_handles_empty_as_parsing_failure():
    spider = BnmSpider()
    menu_only_html = """
    <html>
      <head><title>Scholarships | Bank Negara Malaysia</title></head>
      <body>
        <header><nav><a href="/">Home</a></nav></header>
        <main></main>
      </body>
    </html>
    """
    items = list(spider.parse(_html_response(menu_only_html)))
    assert len(items) == 1
    cleaned = ContentCleaningPipeline().process_item(items[0])
    assert cleaned["retrieval_status"] == "failed"
    assert cleaned["freshness"] == "uncertain"
