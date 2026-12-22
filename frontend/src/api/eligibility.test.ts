import { afterEach, describe, expect, it, vi } from "vitest";
import { confirmProfileChangeProposal } from "./profiles";
import { listPublishedScholarships } from "./eligibility";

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

describe("listPublishedScholarships cursor continuation", () => {
  it("follows X-Has-More and X-Next-Offset headers even across short or empty scan pages", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ id: "sch-1", title: "Alpha" }]), {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Has-More": "true",
            "X-Next-Offset": "400",
          },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ id: "sch-2", title: "Beta" }]), {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "X-Has-More": "false",
          },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const items = await listPublishedScholarships(false);
    expect(items.map((x) => x.id)).toEqual(["sch-1", "sch-2"]);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "/api/v1/scholarships?limit=200",
      expect.any(Object),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "/api/v1/scholarships?limit=200&offset=400",
      expect.any(Object),
    );
  });
});

it("follows advancing catalogue offsets beyond fifty pages", async () => {
  let index = 0;
  vi.stubGlobal("fetch", vi.fn(async () => {
    index += 1;
    return new Response(JSON.stringify([{ id: String(index) }]), {
      headers: {
        "Content-Type": "application/json",
        "X-Has-More": String(index < 51),
        "X-Next-Offset": String(index * 200),
      },
    });
  }));
  expect(await listPublishedScholarships(true)).toHaveLength(51);
});
