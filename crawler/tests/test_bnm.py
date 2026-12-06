"""Unit tests for the Bank Negara Malaysia (BNM) shared-page scholarship spider."""

from __future__ import annotations

import json

from crawler.pipelines import BackendSyncPipeline, ContentCleaningPipeline
from crawler.spiders.bnm import BnmSpider
from scrapy.http import HtmlResponse, Request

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


def test_bnm_splits_shared_page_into_isolated_programmes_with_scoped_pdfs():
    spider = BnmSpider()
    html = _sample_bnm_html(
        undergrad_heading="Kijang Undergraduate Scholarship (Apply Now) 17 April - 26 April 2026"
    )
    raw_items = list(spider.parse(_html_response(html)))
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
    assert "not exceeding 19 years of age" in pre_u["extracted_text"]
    assert "Economics, Accounting and Finance" in pre_u["extracted_text"]
    assert "A-Level: Minimum of 3As" not in pre_u["extracted_text"]
    assert "not exceeding 22 years" not in pre_u["extracted_text"]
    assert "Undergraduate-specific FAQ note" not in pre_u["extracted_text"]

    assert undergrad["programme_id"] == "kijang-undergraduate-scholarship"
    assert undergrad["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert undergrad["attachment_urls"] == [BNM_UNIS_PDF]
    assert "17 April - 26 April 2026" in undergrad["extracted_text"]
    assert "A-Level: Minimum of 3As" in undergrad["extracted_text"]
    assert "Minimum CGPA of 3.50" in undergrad["extracted_text"]
    assert "Economics, Accounting and Finance" in undergrad["extracted_text"]
    assert "8As (A+ and A only)" not in undergrad["extracted_text"]
    assert "not exceeding 19 years" not in undergrad["extracted_text"]

    assert pre_u["content_hash"] != undergrad["content_hash"]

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

    items_2026 = [
        cleaner.process_item(i)
        for i in spider.parse(
            _html_response(
                _sample_bnm_html(
                    undergrad_heading=(
                        "Kijang Undergraduate Scholarship (Apply Now) 17 April - 26 April 2026"
                    )
                )
            )
        )
    ]
    items_2027 = [
        cleaner.process_item(i)
        for i in spider.parse(
            _html_response(
                _sample_bnm_html(
                    undergrad_heading=(
                        "Kijang Undergraduate Scholarship (Applications Open) "
                        "15 April - 25 April 2027"
                    )
                )
            )
        )
    ]
    items_closed = [
        cleaner.process_item(i)
        for i in spider.parse(
            _html_response(
                _sample_bnm_html(undergrad_heading="Kijang Undergraduate Scholarship (Closed)")
            )
        )
    ]

    assert items_2026[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_2027[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_closed[1]["programme_id"] == "kijang-undergraduate-scholarship"
    assert items_2026[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_2027[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_closed[1]["extracted_title"] == "Kijang Undergraduate Scholarship"
    assert items_2026[1]["content_hash"] != items_2027[1]["content_hash"]
    assert "15 April - 25 April 2027" in items_2027[1]["extracted_text"]


def test_bnm_supports_standard_tabpanel_fallback_and_deduplicates():
    spider = BnmSpider()
    fallback_html = """
    <html>
      <body>
        <main>
          <ul role="tablist">
            <li>
              <button role="tab" aria-controls="tab-postgrad">
                Kijang Postgraduate Scholarship
              </button>
            </li>
          </ul>
          <div id="tab-postgrad" role="tabpanel">
            <p>
              Malaysian citizens with First Class or Second Class Upper Honours degree for Master's
              or PhD.
            </p>
          </div>
          <div role="tabpanel">
            <h3>Kijang Postgraduate Scholarship</h3>
            <p>Duplicate responsive block that should be skipped.</p>
          </div>
        </main>
      </body>
    </html>
    """
    items = list(spider.parse(_html_response(fallback_html)))
    assert len(items) == 1
    cleaned = ContentCleaningPipeline().process_item(items[0])
    assert cleaned["programme_id"] == "kijang-postgraduate-scholarship"
    assert cleaned["extracted_title"] == "Kijang Postgraduate Scholarship"
    assert "Master's or PhD" in cleaned["extracted_text"]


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
