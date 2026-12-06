# Phase 4 Frontend Alignment

**Status:** Phase 4A implementation and checks complete. Phase 4B chat UI is deliberately deferred until the Phase 5 go-gate passes; this note records the approved alignment and current API wiring.

**Visual source:** `docs/scholarpal-ui-standard.md` and the existing frontend. Use its warm ivory and soft-grey surfaces, gold primary actions, near-black text, Montserrat typography, restrained borders, and mobile workspace navigation. Keep the existing app shell and component style.

| Screen or flow | Existing project pieces | Phase 4A presentation and behavior |
|---|---|---|
| Eligibility overview (`/eligibility`) | `Navbar`, `Layout`, `Card`, `Badge`, `Button`, `Input`, eligibility result components | Scholarship selection and saved-results overview. Verdict and requirement states include labels/icons, source excerpts, freshness, last verification, status/deadline, and disclaimer. Uses the published-scholarship listing and `GET /eligibility/saved`. |
| Structured what-if | `Input`, `Button`, eligibility result components | Inputs for CGPA, monthly MYR income (including "I don't know" sent as `null`), field, and study level. Scope selector for named, saved, or published scholarships. Labels results "Hypothetical: nothing was saved"; displays changed and unchanged summaries. |
| Profile-change preview | `Button`, `Card` | "Apply to my profile" creates a proposal. Shows before/after values, impact, expiry, and Confirm/Cancel. Confirm and Cancel call profile-change endpoints directly, never through chat. Handles expiry, stale profile, cancellation, and no-change responses in plain language. |
| Existing profile editor | `ProfileChangePage`, `Input`, `Button` | Replaces mock persistence with proposal preview/confirm. Keeps first-time profile creation on its dedicated create endpoint. |
| Optional chat (Phase 4B, later) | `ClarificationChips`, generated chat API types, `GET /chat/status` | Deferred until the Phase 5 evaluation gate passes. It should use the same visual system, status/warm-up states, and typed actions. Chat Confirm calls the same profile-changes endpoint. |

## Shared implementation rules

- Use generated OpenAPI types for API requests and responses; do not duplicate backend contracts by hand.
- Reuse existing UI primitives and keep icons paired with text; do not communicate result state by color alone.
- Keep the access token in memory and the refresh token in its HttpOnly cookie. Logout clears local auth state and query cache even if the logout request fails.
- Keep existing pages and prototype styling consistent with the current app; do not add a second navigation or shell.
- Vitest, jsdom, and Testing Library are configured for frontend component/flow tests. Keep what-if and proposal-confirmation flows covered as the live wiring expands.

## Known API dependencies

- `POST /api/v1/eligibility/evaluate` and `POST /api/v1/eligibility/what-if` evaluate and simulate against approved requirements.
- `GET /api/v1/eligibility/saved` evaluates the authenticated student's saved applications.
- `GET /api/v1/scholarships` lists published, non-demo scholarships for selection.
- Proposal create/get/confirm/cancel endpoints exist under `/api/v1/eligibility/profile-changes`.

## Current implementation boundary

Phase 4A connects the structured eligibility, what-if, and profile-proposal flows to the backend. TypeScript, the production build, the frontend flow tests, focused backend endpoint tests, and engine/chat agreement checks pass. The optional chat panel remains deferred until the evaluation gate is passed. This work uses the existing UI guide and components and does not introduce a new app shell or visual system.
