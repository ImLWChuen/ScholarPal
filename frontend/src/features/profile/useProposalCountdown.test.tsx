import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useProposalCountdown } from "./useProposalCountdown";

describe("useProposalCountdown", () => {
  afterEach(() => vi.useRealTimers());

  it("ticks once per second", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T12:00:00Z"));
    const { result } = renderHook(() =>
      useProposalCountdown("2026-12-06T12:15:00Z", "2026-12-06T12:00:00Z"),
    );
    expect(result.current).toBe(900);
    act(() => vi.advanceTimersByTime(1000));
    expect(result.current).toBe(899);
  });

  it("uses server time when the client clock is skewed", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T11:58:00Z"));
    const { result } = renderHook(() =>
      useProposalCountdown("2026-12-06T12:17:00Z", "2026-12-06T12:02:00Z"),
    );
    expect(result.current).toBe(900);
  });

  it("recomputes after returning to a hidden tab and reaches zero", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T12:00:00Z"));
    const { result } = renderHook(() =>
      useProposalCountdown("2026-12-06T12:15:00Z", "2026-12-06T12:00:00Z"),
    );

    act(() => {
      vi.setSystemTime(new Date("2026-12-06T12:10:00Z"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(result.current).toBe(300);

    act(() => {
      vi.setSystemTime(new Date("2026-12-06T12:15:01Z"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(result.current).toBe(0);
  });
});
