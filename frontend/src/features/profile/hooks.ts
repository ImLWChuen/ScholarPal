import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import {
  evaluateScholarshipEligibility,
  evaluateWhatIfEligibility,
  getPublishedEligibility,
  getPublishedScholarship,
  listPublishedScholarships,
} from "../../api/eligibility";
import {
  cancelProfileChangeProposal,
  confirmProfileChangeProposal,
  createMyProfile,
  createProfileChangeProposal,
  deleteMyProfile,
  getMyProfile,
  updateMySupplementaryProfile,
} from "../../api/profiles";
import type {
  EligibilityWhatIfRequest,
  SimulationOverrides,
  StudentProfileCreateRequest,
} from "../../types/api";
import { applicationKeys } from "../applications/hooks";
import { taskKeys } from "../applications/taskHooks";
import { comparisonKeys } from "../comparison/hooks";
import { notificationKeys } from "../notifications/hooks";

export const profileKeys = {
  all: ["profile"] as const,
  me: () => [...profileKeys.all, "me"] as const,
};

export const eligibilityKeys = {
  all: ["eligibility"] as const,
  publishedList: () => [...eligibilityKeys.all, "published-scholarships"] as const,
  publishedDetail: (scholarshipId: string) =>
    [...eligibilityKeys.all, "published-scholarship", scholarshipId] as const,
  publishedBatch: () => [...eligibilityKeys.all, "published-batch"] as const,
  savedBatch: () => [...eligibilityKeys.all, "saved-batch"] as const,
  scholarship: (scholarshipId: string) =>
    [...eligibilityKeys.all, "scholarship", scholarshipId] as const,
};

export function useMyProfile(enabled = true) {
  return useQuery({
    queryKey: profileKeys.me(),
    queryFn: getMyProfile,
    enabled,
    retry: false,
  });
}

export function useScholarshipEligibility(scholarshipId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: eligibilityKeys.scholarship(scholarshipId ?? ""),
    queryFn: () => evaluateScholarshipEligibility(scholarshipId!),
    enabled: Boolean(scholarshipId) && enabled,
    retry: false,
  });
}

export function usePublishedScholarships(enabled = true) {
  return useQuery({
    queryKey: eligibilityKeys.publishedList(),
    queryFn: listPublishedScholarships,
    enabled,
    retry: false,
  });
}

export function usePublishedScholarship(scholarshipId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: eligibilityKeys.publishedDetail(scholarshipId ?? ""),
    queryFn: () => getPublishedScholarship(scholarshipId!),
    enabled: Boolean(scholarshipId) && enabled,
    retry: false,
  });
}

export function usePublishedEligibility(enabled = true) {
  return useQuery({
    queryKey: eligibilityKeys.publishedBatch(),
    queryFn: getPublishedEligibility,
    enabled,
    retry: false,
  });
}

export function useWhatIfEligibility() {
  return useMutation({
    mutationFn: (payload: EligibilityWhatIfRequest) => evaluateWhatIfEligibility(payload),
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
      queryClient.invalidateQueries({ queryKey: applicationKeys.all });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: taskKeys.all });
      queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}

export function useCancelProfileChange() {
  return useMutation({
    mutationFn: (proposalId: string) => cancelProfileChangeProposal(proposalId),
  });
}

export function useUpdateSupplementaryProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (supplementaryData: Record<string, unknown>) =>
      updateMySupplementaryProfile(supplementaryData),
    onSuccess: (updated) => {
      queryClient.setQueryData(profileKeys.me(), updated);
    },
  });
}

export function useDeleteMyProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => deleteMyProfile(),
    onSuccess: () => {
      queryClient.setQueryData(profileKeys.me(), null);
      queryClient.invalidateQueries({ queryKey: profileKeys.all });
      queryClient.invalidateQueries({ queryKey: eligibilityKeys.all });
      queryClient.invalidateQueries({ queryKey: comparisonKeys.all });
    },
  });
}
