import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addComparisonBoardItem,
  getCurrentComparisonBoard,
  removeComparisonBoardItem,
  replaceComparisonBoard,
  type ComparisonCostParams,
} from "../../api/comparisons";
import { createOffer, deleteOffer, listOffers, updateOffer } from "../../api/offers";
import type {
  AwardOfferCreate,
  AwardOfferUpdate,
  ComparisonAddItemRequest,
  ComparisonBoardReplaceRequest,
  ComparisonItemRef,
} from "../../types/api";

export const comparisonKeys = {
  all: ["comparisons"] as const,
  board: (cost?: ComparisonCostParams) =>
    [
      "comparisons",
      "current",
      cost?.estimated_annual_cost ?? null,
      cost?.cost_currency ?? "MYR",
    ] as const,
};

export const offerKeys = {
  all: ["offers"] as const,
  list: () => ["offers", "list"] as const,
};

export function useComparisonBoard(cost?: ComparisonCostParams, enabled = true) {
  return useQuery({
    queryKey: comparisonKeys.board(cost),
    queryFn: () => getCurrentComparisonBoard(cost),
    enabled,
  });
}

export function useReplaceComparisonBoard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ComparisonBoardReplaceRequest) => replaceComparisonBoard(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useAddComparisonBoardItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ComparisonAddItemRequest) => addComparisonBoardItem(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useRemoveComparisonBoardItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      itemType,
      itemId,
      cost,
    }: {
      itemType: ComparisonItemRef["item_type"];
      itemId: string;
      cost?: ComparisonCostParams;
    }) => removeComparisonBoardItem(itemType, itemId, cost),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useOffers(enabled = true) {
  return useQuery({
    queryKey: offerKeys.list(),
    queryFn: listOffers,
    enabled,
  });
}

export function useCreateOffer() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: AwardOfferCreate) => createOffer(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: offerKeys.all });
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useUpdateOffer() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ offerId, payload }: { offerId: string; payload: AwardOfferUpdate }) =>
      updateOffer(offerId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: offerKeys.all });
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useDeleteOffer() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (offerId: string) => deleteOffer(offerId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: offerKeys.all });
      void queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}
