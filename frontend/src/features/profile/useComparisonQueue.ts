import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { getPublishedScholarship } from "../../api/eligibility";
import type { ScholarshipRead } from "../../types/api";
import {
  getStoredComparisonIds,
  saveStoredComparisonIds,
} from "../../utils/comparisonStorage";
import { eligibilityKeys } from "./hooks";

/**
 * Manages the local comparison queue while verifying IDs absent from the capped
 * catalogue list through the detail endpoint before pruning them.
 * - Deletes an ID only when the detail lookup confirms HTTP 404.
 * - Preserves IDs when detail lookup fails with transport or 5xx errors.
 * - Exposes fetched scholarships beyond the 200-item list cap so ComparisonPage
 *   can still render them.
 */
export function useComparisonQueue(
  publishedScholarships: ScholarshipRead[],
  isListLoading: boolean,
  isListError: boolean
) {
  const queryClient = useQueryClient();
  const [comparisonIds, setComparisonIds] = useState<string[]>(() => getStoredComparisonIds());
  const [extraScholarshipsById, setExtraScholarshipsById] = useState<
    Record<string, ScholarshipRead>
  >({});

  const publishedIdSet = useMemo(
    () => new Set(publishedScholarships.map((item) => item.id)),
    [publishedScholarships]
  );

  const absentIdsKey = useMemo(() => {
    if (isListLoading || isListError) return "";
    return comparisonIds.filter((id) => !publishedIdSet.has(id)).join("\0");
  }, [comparisonIds, publishedIdSet, isListLoading, isListError]);

  useEffect(() => {
    if (!absentIdsKey) return;
    let cancelled = false;
    const absentIds = absentIdsKey.split("\0").filter(Boolean);

    void (async () => {
      const confirmedNotFound = new Set<string>();
      const resolvedExtras: Record<string, ScholarshipRead> = {};

      await Promise.all(
        absentIds.map(async (schId) => {
          try {
            const detail = await queryClient.fetchQuery({
              queryKey: eligibilityKeys.publishedDetail(schId),
              queryFn: () => getPublishedScholarship(schId),
              staleTime: 60_000,
              retry: false,
            });
            resolvedExtras[schId] = detail;
          } catch (err) {
            if (err instanceof ApiError && err.status === 404) {
              confirmedNotFound.add(schId);
            }
          }
        })
      );

      if (cancelled) return;

      if (Object.keys(resolvedExtras).length > 0) {
        setExtraScholarshipsById((prev) => ({ ...prev, ...resolvedExtras }));
      }

      if (confirmedNotFound.size > 0) {
        setComparisonIds((prev) => {
          const pruned = prev.filter((id) => !confirmedNotFound.has(id));
          if (pruned.length !== prev.length) {
            saveStoredComparisonIds(pruned);
            return pruned;
          }
          return prev;
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [absentIdsKey, queryClient]);

  const updateComparisonIds = (next: string[]) => {
    setComparisonIds(next);
    saveStoredComparisonIds(next);
  };

  return {
    comparisonIds,
    setComparisonIds: updateComparisonIds,
    extraScholarshipsById,
  };
}
