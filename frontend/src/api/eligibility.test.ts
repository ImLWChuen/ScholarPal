import { afterEach, describe, expect, it, vi } from "vitest";
import { confirmProfileChangeProposal } from "./profiles"

afterEach(() => vi.unstubAllGlobals());

describe("confirmProfileChange HTTP contract", () => {
  it("resolves with the confirmation result after an HTTP 200", async () => {
    const result = {
      proposal_id: "proposal-1",
      applied_changes: [],
      impact: {},
      tasks_created: 1,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(result), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(confirmProfileChangeProposal("proposal-1")).resolves.toEqual(result);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/eligibility/profile-changes/proposal-1/confirm",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("rejects an HTTP 409 instead of returning a confirmation result", async () => {
    const errorBody = {
      detail: { code: "profile_changed", message: "Create a new proposal." },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify(errorBody), {
          status: 409,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    await expect(confirmProfileChangeProposal("proposal-1")).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      details: errorBody,
    });
  });
});
