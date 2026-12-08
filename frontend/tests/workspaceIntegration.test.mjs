import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createServer } from "vite";

let viteServer;

before(async () => {
  viteServer = await createServer({
    root: process.cwd(),
    logLevel: "error",
    server: { middlewareMode: true },
    appType: "custom",
  });
});

after(async () => {
  if (viteServer) {
    await viteServer.close();
  }
});

describe("Frontend API Integration Suite (Shared apiClient, Auth Refresh, and Domain Endpoints)", () => {
  it("sends draft corrections and re-verification to the selected version and reads its evidence", async () => {
    const api = await viteServer.ssrLoadModule("/src/api/adminReviews.ts");
    const originalFetch = globalThis.fetch;
    const requests = [];
    const detail = {
      version_id: "draft/7", review_status: "draft",
      requirement_verifications: [{requirement_id: "age", jev_label: "supported"}],
    };
    globalThis.fetch = async (url, options) => {
      requests.push([String(url), options.method, options.body]);
      return Response.json(detail);
    };
    try {
      const payload = {title: "Revised award", expected_status: "draft"};
      assert.deepEqual(await api.updateAdminReviewDraft(detail.version_id, payload), detail);
      assert.deepEqual(await api.reverifyAdminReview(detail.version_id), detail);
      assert.deepEqual(requests, [
        ["/api/v1/admin/reviews/draft%2F7", "PATCH", JSON.stringify(payload)],
        ["/api/v1/admin/reviews/draft%2F7/reverify", "POST", undefined],
      ]);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });


  it("attaches Bearer token, refreshes automatically on 401, and retries request", async () => {
    const clientMod = await viteServer.ssrLoadModule("/src/api/client.ts");
    const appsMod = await viteServer.ssrLoadModule("/src/api/applications.ts");

    clientMod.setAccessToken("expired-token-123");
    const calls = [];
    const originalFetch = globalThis.fetch;

    globalThis.fetch = async (url, options = {}) => {
      calls.push({ url: String(url), options });
      if (String(url).includes("/api/v1/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "fresh-token-456", expires_in: 900 }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      const authHeader = options.headers?.Authorization;
      if (authHeader === "Bearer expired-token-123") {
        return new Response(JSON.stringify({ detail: "Token expired" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        });
      }
      assert.equal(authHeader, "Bearer fresh-token-456");
      return new Response(
        JSON.stringify([
          {
            id: "app_1",
            student_id: "usr_1",
            scholarship_id: "sch-khazanah-global-2026",
            stage: "Preparing",
            created_at: "2026-12-05T10:00:00Z",
            updated_at: "2026-12-05T11:00:00Z",
          },
        ]),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    };

    try {
      const result = await appsMod.listApplications();
      assert.equal(result.length, 1);
      assert.equal(result[0].id, "app_1");
      assert.equal(calls.length, 3);
      assert.equal(clientMod.getAccessToken(), "fresh-token-456");
    } finally {
      globalThis.fetch = originalFetch;
      clientMod.setAccessToken(null);
    }
  });

  it("handles profile 404 as null, proposal creation/confirmation/cancellation, and structured 409 errors", async () => {
    const profilesMod = await viteServer.ssrLoadModule("/src/api/profiles.ts");
    const clientMod = await viteServer.ssrLoadModule("/src/api/client.ts");
    const originalFetch = globalThis.fetch;
    clientMod.setAccessToken("valid-student-token");

    const requests = [];
    globalThis.fetch = async (url, options = {}) => {
      requests.push({ url: String(url), method: options.method || "GET", body: options.body });
      const u = String(url);
      if (u.endsWith("/api/v1/profiles/me")) {
        return new Response(JSON.stringify({ detail: "Profile not found" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (u.endsWith("/api/v1/eligibility/profile-changes") && options.method === "POST") {
        return new Response(
          JSON.stringify({
            proposal_id: "prop_abc",
            status: "pending",
            expires_at: "2026-12-05T15:00:00Z",
            changes: [{ field: "cgpa", label: "CGPA", before: 3.5, after: 3.88 }],
            impact: {
              scope: "all",
              items: [],
              evaluated_count: 3,
              changed_count: 1,
              unchanged_count: 2,
              evaluated_at: "2026-12-05T14:45:00Z",
              truncated: false,
            },
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (u.endsWith("/api/v1/eligibility/profile-changes/prop_abc/confirm")) {
        return new Response(
          JSON.stringify({
            proposal_id: "prop_abc",
            applied_changes: [{ field: "cgpa", label: "CGPA", before: 3.5, after: 3.88 }],
            impact: {
              scope: "all",
              items: [],
              evaluated_count: 3,
              changed_count: 1,
              unchanged_count: 2,
              evaluated_at: "2026-12-05T14:46:00Z",
              truncated: false,
            },
            tasks_created: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 200 });
    };

    try {
      const me = await profilesMod.getMyProfile();
      assert.equal(me, null);

      const proposal = await profilesMod.createProfileChangeProposal({
        cgpa: 3.88,
        household_income: null,
      });
      assert.equal(proposal.proposal_id, "prop_abc");
      const sentBody = JSON.parse(requests[1].body);
      assert.equal(sentBody.overrides.household_income, null);

      const confirmed = await profilesMod.confirmProfileChangeProposal("prop_abc");
      assert.equal(confirmed.tasks_created, 1);

      const parsedErr = profilesMod.parseProfileApiError(
        new clientMod.ApiError(409, "Conflict", {
          detail: { code: "proposal_expired", message: "Proposal has expired." },
        })
      );
      assert.equal(parsedErr.code, "proposal_expired");
      assert.equal(parsedErr.message, "Proposal has expired.");
    } finally {
      globalThis.fetch = originalFetch;
      clientMod.setAccessToken(null);
    }
  });

  it("calls checklist, interview, notification, and reminder endpoints without duplicated fetch logic", async () => {
    const prepMod = await viteServer.ssrLoadModule("/src/api/preparation.ts");
    const intMod = await viteServer.ssrLoadModule("/src/api/interviews.ts");
    const notifMod = await viteServer.ssrLoadModule("/src/api/notifications.ts");
    const remMod = await viteServer.ssrLoadModule("/src/api/reminders.ts");
    const originalFetch = globalThis.fetch;

    const hitEndpoints = [];
    globalThis.fetch = async (url, options = {}) => {
      hitEndpoints.push(`${options.method || "GET"} ${url}`);
      return new Response(JSON.stringify({ message: "ok", items: [], readiness: { ready_count: 1, total_required: 2, readiness_percentage: 50, status: "partial", display: "50.00%" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    try {
      await prepMod.getApplicationChecklist("app_99");
      await prepMod.updateChecklistItem("app_99", "chk_1", { is_ready: true });
      await intMod.createInterview({
        application_id: "app_99",
        scheduled_at: "2026-12-15T02:00:00Z",
        duration_minutes: 45,
        round_name: "Panel",
      });
      await notifMod.listNotifications();
      await notifMod.updateNotification("notif_1", { is_read: true });
      await remMod.createReminder({ application_id: "app_99", days_before: 3 });

      assert.deepEqual(hitEndpoints, [
        "GET /api/v1/applications/app_99/checklist",
        "PATCH /api/v1/applications/app_99/checklist/chk_1",
        "POST /api/v1/interviews",
        "GET /api/v1/notifications?skip=0&limit=100",
        "PATCH /api/v1/notifications/notif_1",
        "POST /api/v1/reminders",
      ]);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("Frontend Component Suite (ReadinessBar, ProposalCard, DashboardPage, Navbar)", () => {
  it("renders N/A for unknown/empty document requirements and exact percentages for partial/complete", async () => {
    const { ReadinessBar } = await viteServer.ssrLoadModule("/src/components/ReadinessBar.tsx");

    const naHtml = renderToStaticMarkup(
      React.createElement(ReadinessBar, {
        readiness: {
          ready_count: 0,
          total_required: null,
          readiness_percentage: null,
          status: "not_available",
          display: "Not available",
        },
      })
    );
    assert.match(naHtml, /N\/A \(Not Available\)/);
    assert.doesNotMatch(naHtml, /100%/);

    const partialHtml = renderToStaticMarkup(
      React.createElement(ReadinessBar, {
        readiness: {
          ready_count: 2,
          total_required: 3,
          readiness_percentage: 66.67,
          status: "partial",
          display: "66.67%",
        },
      })
    );
    assert.match(partialHtml, /66\.67%/);
    assert.match(partialHtml, /2 of 3 required ready/);
  });

  it("renders ProposalCard before/after values preserving Rule 5 Not disclosed income", async () => {
    const { ProposalCard } = await viteServer.ssrLoadModule("/src/components/ProposalCard.tsx");

    const html = renderToStaticMarkup(
      React.createElement(ProposalCard, {
        proposal: {
          proposal_id: "prop_1",
          status: "pending",
          expires_at: new Date(Date.now() + 10 * 60 * 1000).toISOString(),
          changes: [
            {
              field: "household_income",
              label: "Household Income",
              unit: "MYR",
              before: null,
              after: 4500,
            },
          ],
          impact: {
            scope: "all",
            items: [],
            evaluated_count: 2,
            changed_count: 0,
            unchanged_count: 2,
            evaluated_at: new Date().toISOString(),
            truncated: false,
          },
        },
        onConfirm: () => {},
        onCancel: () => {},
      })
    );
    assert.match(html, /Not disclosed/);
    assert.match(html, /RM 4,500\.00/);
    assert.match(html, /Confirm &amp; Save Changes/);
  });

  it("renders DashboardPage with live TanStack Query cache data and graceful missing-deadline fallback", async () => {
    const { DashboardPage } = await viteServer.ssrLoadModule("/src/pages/DashboardPage.tsx");
    const AuthMod = await viteServer.ssrLoadModule("/src/features/auth/AuthContext.tsx");

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    queryClient.setQueryData(["eligibility", "published-scholarships"], [
      {
        id: "sch-khazanah-global-2026",
        title: "Yayasan Khazanah Global Scholarship Programme 2026",
        provider: "Yayasan Khazanah",
        official_portal_url: "https://www.yayasankhazanah.com.my/scholarships/global",
        freshness: "fresh",
        status: "open",
        application_cycle: "2026",
        coverage_details: {
          tuition: "Full",
          monthly_allowance: 2500,
          bond_years: 5,
        },
        study_levels: ["Undergraduate"],
        fields_of_study: ["Engineering"],
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    queryClient.setQueryData(
      ["applications", "list"],
      [
        {
          id: "app_live_1",
          student_id: "usr_1",
          scholarship_id: "sch-khazanah-global-2026",
          scholarship_title: "Yayasan Khazanah Global Scholarship 2026",
          scholarship_provider: "Yayasan Khazanah",
          scholarship_deadline: null,
          stage: "Preparing",
          created_at: "2026-12-05T10:00:00Z",
          updated_at: "2026-12-05T12:00:00Z",
          readiness: {
            ready_count: 1,
            total_required: 2,
            readiness_percentage: 50,
            status: "partial",
            display: "50.00%",
          },
        },
      ]
    );
    queryClient.setQueryData(
      ["interviews", "list"],
      [
        {
          id: "int_live_1",
          application_id: "app_live_1",
          scholarship_title: "Yayasan Khazanah Global Scholarship 2026",
          round_name: "Panel Assessment",
          scheduled_at: new Date(Date.now() + 86400000).toISOString(),
          duration_minutes: 60,
          status: "rescheduled",
          has_conflict: true,
          created_at: "2026-12-05T12:00:00Z",
        },
      ]
    );
    queryClient.setQueryData(
      ["notifications", "list"],
      [
        {
          id: "notif_live_1",
          user_id: "usr_1",
          title: "Interview Rescheduled",
          content: "Panel Assessment moved to tomorrow.",
          is_read: false,
          link: "/interviews#interview-int_live_1",
          created_at: "2026-12-05T12:05:00Z",
        },
      ]
    );

    const html = renderToStaticMarkup(
      React.createElement(
        QueryClientProvider,
        { client: queryClient },
        React.createElement(
          AuthMod.AuthProvider,
          null,
          React.createElement(MemoryRouter, null, React.createElement(DashboardPage))
        )
      )
    );

    assert.match(html, /Total applications/);
    assert.match(html, /Applications by stage/);
    assert.match(html, /Yayasan Khazanah Global Scholarship 2026/);
    assert.match(html, /Deadline TBA/);
    assert.match(html, /Conflict/);
    assert.match(html, /Rescheduled/);
    assert.match(html, /Interview Rescheduled/);
  });

  it("renders Navbar initials and ScholarshipDetailPage Rule 7 portal boundary cleanly", async () => {
    const { getUserInitials, Navbar } = await viteServer.ssrLoadModule(
      "/src/components/Navbar.tsx"
    );
    const { ScholarshipDetailPage } = await viteServer.ssrLoadModule(
      "/src/pages/ScholarshipDetailPage.tsx"
    );
    const AuthMod = await viteServer.ssrLoadModule("/src/features/auth/AuthContext.tsx");

    assert.equal(getUserInitials("Ahmad bin Abdullah", "ahmad@example.com"), "AA");
    assert.equal(getUserInitials("", "student@example.com"), "S");

    // Provide minimal window/localStorage shim for SSR rendering of ScholarshipDetailPage
    globalThis.localStorage = {
      getItem: () => null,
      setItem: () => {},
      removeItem: () => {},
    };
    globalThis.sessionStorage = {
      getItem: () => null,
      setItem: () => {},
      removeItem: () => {},
    };

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    queryClient.setQueryData(["eligibility", "published-scholarships"], [
      {
        id: "sch-khazanah-global-2026",
        title: "Yayasan Khazanah Global Scholarship Programme 2026",
        provider: "Yayasan Khazanah",
        official_portal_url: "https://www.yayasankhazanah.com.my/scholarships/global",
        freshness: "fresh",
        status: "open",
        application_cycle: "2026",
        coverage_details: {
          tuition: "Full",
          monthly_allowance: 2500,
          bond_years: 5,
        },
        study_levels: ["Undergraduate"],
        fields_of_study: ["Engineering"],
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);

    const html = renderToStaticMarkup(
      React.createElement(
        QueryClientProvider,
        { client: queryClient },
        React.createElement(
          AuthMod.AuthProvider,
          null,
          React.createElement(
            MemoryRouter,
            { initialEntries: ["/scholarships/sch-khazanah-global-2026"] },
            React.createElement(Navbar),
            React.createElement(
              Routes,
              null,
              React.createElement(Route, {
                path: "/scholarships/:id",
                element: React.createElement(ScholarshipDetailPage),
              })
            )
          )
        )
      )
    );

    assert.match(html, /Visit Official Portal/);
    assert.match(html, /Rule 7: ScholarPal is an advisory tool/);
    assert.match(html, /Save Scholarship/);
    assert.match(html, /Start Application/);
  });
});
