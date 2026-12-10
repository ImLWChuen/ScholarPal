# Module 6 comparison frontend handoff

The comparison API provides a saved three-slot board and a live matrix for published scholarships and the signed-in student's award offers.

**The frontend developer owns the visual layout, styling, component hierarchy, and interaction design.** A table or cards, and a modal or inline replacement picker, are all valid.

## Integrating the board

1. Load the saved board from `GET /api/v1/comparisons/current`. Replace the local comparison state currently managed by `comparisonStorage.ts` and `useComparisonQueue.ts` with the server response. If you import previous browser selections, validate them against the signed-in student's catalogue and ask before overwriting an existing server board.
2. Use published scholarship IDs for scholarship selections and `GET /api/v1/offers` for the signed-in student's real award offers. Remove the hardcoded “USM Vice-Chancellor Merit Grant” from the comparison page.
3. Render `matrix.options` in the order returned. Use the pair `item_type` and `item_id` as the key. A scholarship and an offer for the same scholarship occupy two distinct slots.
4. Update local state from the response after each board request. If `pruned_items` is present and nonempty, those saved references have been removed. Reload after a stale replacement returns `404`.
5. Keep entered cost and currency in the current UI state and pass them on each desired calculation. The server persists only the item references. `POST /matrix` supports temporary comparisons without changing the board.

## Requests

All paths below are relative to `/api/v1/comparisons`. Every request requires `Authorization: Bearer <student_jwt>`. Include `Content-Type: application/json` for JSON bodies.

| Method and path | Input | Successful response |
|---|---|---|
| `GET /current` | Optional query parameters `estimated_annual_cost` and `cost_currency` | `200 Board`. A first visit returns empty `items` and `matrix.options`, with `matrix.count` set to 0. |
| `PUT /current` | JSON with `items` containing zero to three unique references, plus optional cost fields | `200 Board`. Items replace the entire board in the submitted order. Use `{"items":[]}` to clear it. |
| `POST /current/items` | JSON item reference, optional pair `replace_item_type` and `replace_item_id`, and optional cost fields | `200 Board`. A new item appends, an existing item is idempotent, and an explicit replacement keeps the target's position. |
| `DELETE /current/items/{item_type}/{item_id}` | Item type and URL-encoded item ID in the path, plus optional cost query parameters | `200 Board`. The response contains the remaining items and matrix. |
| `POST /matrix` | JSON with `items` containing one to three unique references, plus optional cost fields | `200 Matrix`, with the same shape as `Board.matrix`. |

An item reference carries `item_type` (`scholarship` or `award_offer`) and the original ID as `item_id`. Send the public ID verbatim. `estimated_annual_cost` accepts a finite nonnegative number, including zero. `cost_currency` defaults to `MYR` and accepts three ASCII letters, normalized to uppercase. Response cost fields are null when cost was omitted.

For example, `GET /current?estimated_annual_cost=30000&cost_currency=MYR` loads and prices the saved board. `DELETE /current/items/award_offer/offer-17?estimated_annual_cost=30000&cost_currency=MYR` removes an offer and reprices the remaining selections. Both requests have no body.

Example `PUT /current` body

```json
{
  "items": [{"item_type": "scholarship", "item_id": "sch-42"}],
  "estimated_annual_cost": 30000,
  "cost_currency": "MYR"
}
```

Example `POST /current/items` body

```json
{"item_type": "award_offer", "item_id": "offer-17"}
```

Example `POST /matrix` body

```json
{
  "items": [
    {"item_type": "scholarship", "item_id": "sch-42"},
    {"item_type": "award_offer", "item_id": "offer-17"}
  ],
  "estimated_annual_cost": 30000,
  "cost_currency": "MYR"
}
```

## Response shapes

This board response illustrates the shape shared by GET, PUT, POST add or replace, and DELETE. A stateless matrix response is the nested `matrix` object by itself, with an option per requested item.

```json
{
  "board_id": "cmp_current_student-123",
  "max_items": 3,
  "items": [{"item_type": "scholarship", "item_id": "sch-42"}],
  "pruned_items": [],
  "matrix": {
    "max_items": 3,
    "count": 1,
    "estimated_annual_cost": 30000.0,
    "cost_currency": "MYR",
    "has_student_profile": true,
    "options": [
      {
        "item_type": "scholarship",
        "item_id": "sch-42",
        "scholarship_id": "sch-42",
        "application_id": "app-13",
        "offer_id": null,
        "title": "Example Undergraduate Scholarship",
        "provider": "Example Foundation",
        "application_cycle": "2026",
        "deadline": "2026-12-31T16:00:00Z",
        "official_portal_url": "https://example.org/scholarships",
        "freshness": "uncertain",
        "offer_decision": null,
        "currency": "MYR",
        "tuition_coverage": "Full tuition",
        "monthly_allowance": 1500.0,
        "estimated_annual_support": 18000.0,
        "support_basis": "allowance_only",
        "estimated_annual_cost": 30000.0,
        "cost_currency": "MYR",
        "estimated_funding_gap": 12000.0,
        "funding_gap_note": "Calculated from disclosed allowance only; tuition coverage text is not quantified.",
        "bond_duration_years": null,
        "bond_notes": null,
        "other_benefits": [],
        "coverage_summary": null,
        "eligibility": {
          "overall_status": "Needs clarification",
          "satisfied_count": 1,
          "unmet_count": 0,
          "unresolved_count": 1,
          "total_requirements": 2
        },
        "readiness": {
          "ready_count": 1,
          "total_required": 2,
          "readiness_percentage": 50.0,
          "status": "partial",
          "display": "50.00%"
        }
      }
    ]
  }
}
```

Award-offer options use `item_type: "award_offer"`, include the offer ID and its linked application ID, and use the offer response deadline and decision. Published scholarship options use the approved version's application deadline. `eligibility` and `readiness` are nullable. Readiness may also have `status: "not_available"` and a null percentage for an active application without known mandatory documents.

## Errors and slot replacement

| Status | How to handle it |
|---|---|
| `401` | Prompt the user to sign in again when their session is missing or invalid. |
| `403` | The account lacks the student role or is inactive. |
| `404` | The selected item or replacement target is unavailable. This also covers award offers the signed-in student cannot access. Reload the board and available items. |
| `409` | Read `detail.code`. For `comparison_limit_reached`, offer the current slots as replacement choices. For `item_already_in_comparison`, keep the board as returned by the last successful read and indicate that the proposed item is already in another slot. |
| `422` | `detail` is a validation error array. Correct invalid fields, duplicate references, a missing half of a replacement pair, or the number of items. |

Example fourth-item response

```json
{
  "detail": {
    "code": "comparison_limit_reached",
    "message": "Comparison board is limited to 3 items. Remove an existing item or specify replace_item_type and replace_item_id to replace one.",
    "max_items": 3,
    "current_items": [
      {"item_type": "scholarship", "item_id": "sch-42", "title": "Award A", "provider": "Foundation A"},
      {"item_type": "scholarship", "item_id": "sch-51", "title": "Award B", "provider": "Foundation B"},
      {"item_type": "award_offer", "item_id": "offer-17", "title": "Award C", "provider": "University C"}
    ]
  }
}
```

If the student chooses the third slot, retry `POST /current/items` with a single request that replaces the offer in place.

```json
{
  "item_type": "scholarship",
  "item_id": "sch-60",
  "replace_item_type": "award_offer",
  "replace_item_id": "offer-17",
  "estimated_annual_cost": 30000,
  "cost_currency": "MYR"
}
```

## Required display behavior

- **Rules 1 and 2.** Display `eligibility.overall_status` and its counts directly from the backend. When eligibility is null, show that an eligibility result is unavailable.
- **Rule 4.** Show a visible warning badge when `freshness === "uncertain"`. Published information remains available for comparison with the warning.
- **Rule 5.** Display null financial, bond, or gap values as “Not disclosed” or “Not available”. Preserve explicit zero amounts and zero-year bonds. Show `funding_gap_note` when supplied, including missing support, unknown currency, currency mismatch, or unquantified tuition. `allowance_only` annualizes the disclosed monthly allowance. `offer_amount` treats the recorded amount as annual support for this estimate because the current offer model has no payment-period field. Label the gap as an estimate and surface that assumption when displaying it for an offer. Display coverage text and benefits as text.
- **Rule 7.** Open `official_portal_url` as an external provider link when present. Students submit applications and accept awards through the relevant provider. The comparison board does not perform those actions.
- **Rule 8.** Use the current authenticated session for saved boards, applications, and offers. Clear cached comparison data on logout or account change.
