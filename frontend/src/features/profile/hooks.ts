import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import {
  cancelProfileChangeProposal,
  confirmProfileChangeProposal,
  createMyProfile,
  createProfileChangeProposal,
  getMyProfile,
} from "../../api/profiles";
import type {
  SimulationOverrides,
  StudentProfileCreateRequest,
} from "../../types/api";

export const profileKeys = {
  all: ["profile"] as const,
  me: () => [...profileKeys.all, "me"] as const,
};

export const eligibilityKeys = {
  all: ["eligibility"] as const,
};

export function useMyProfile(enabled = true) {
  return useQuery({
    queryKey: profileKeys.me(),
    queryFn: getMyProfile,
    enabled,
    retry: false,
  });
}

export function useCreateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: StudentProfileCreateRequest) => createMyProfile(payload),
    onSuccess: (created) => {
      queryClient.setQueryData(profileKeys.me(), created);
      queryClient.invalidateQueries({ queryKey: eligibilityKeys.all });
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        queryClient.invalidateQueries({ queryKey: profileKeys.me() });
      }
    },
  });
}

export function useCreateProfileChangeProposal() {
  return useMutation({
    mutationFn: (overrides: SimulationOverrides) => createProfileChangeProposal(overrides),
  });
}

export function useConfirmProfileChange() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (proposalId: string) => confirmProfileChangeProposal(proposalId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: profileKeys.me() });
      queryClient.invalidateQueries({ queryKey: eligibilityKeys.all });
    },
  });
}

export function useCancelProfileChange() {
  return useMutation({
    mutationFn: (proposalId: string) => cancelProfileChangeProposal(proposalId),
  });
}
