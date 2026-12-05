import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createApplication,
  createChecklistItem,
  deleteChecklistItem,
  getApplicationChecklist,
  getApplicationReadiness,
  listMyApplications,
  syncChecklistRequirements,
  updateChecklistItem,
} from "../../api/preparation";
import type {
  ApplicationStage,
  DocumentChecklistItemCreateRequest,
  DocumentChecklistItemUpdate,
} from "../../types/api";

export const preparationKeys = {
  all: ["applications"] as const,
  list: () => [...preparationKeys.all, "list"] as const,
  checklist: (applicationId: string) =>
    [...preparationKeys.all, applicationId, "checklist"] as const,
  readiness: (applicationId: string) =>
    [...preparationKeys.all, applicationId, "readiness"] as const,
};

export function useMyApplications(enabled = true) {
  return useQuery({
    queryKey: preparationKeys.list(),
    queryFn: () => listMyApplications(),
    enabled,
  });
}

export function useCreateApplication() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      scholarshipId,
      stage,
    }: {
      scholarshipId: string;
      stage?: ApplicationStage;
    }) => createApplication(scholarshipId, stage),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: preparationKeys.list() });
    },
  });
}

export function useApplicationChecklist(applicationId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: preparationKeys.checklist(applicationId ?? ""),
    queryFn: () => getApplicationChecklist(applicationId!),
    enabled: Boolean(applicationId) && enabled,
  });
}

export function useApplicationReadiness(applicationId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: preparationKeys.readiness(applicationId ?? ""),
    queryFn: () => getApplicationReadiness(applicationId!),
    enabled: Boolean(applicationId) && enabled,
  });
}

export function useCreateChecklistItem(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: DocumentChecklistItemCreateRequest) =>
      createChecklistItem(applicationId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: preparationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: preparationKeys.readiness(applicationId) });
    },
  });
}

export function useUpdateChecklistItem(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      itemId,
      payload,
    }: {
      itemId: string;
      payload: DocumentChecklistItemUpdate;
    }) => updateChecklistItem(applicationId, itemId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: preparationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: preparationKeys.readiness(applicationId) });
    },
  });
}

export function useDeleteChecklistItem(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: string) => deleteChecklistItem(applicationId, itemId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: preparationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: preparationKeys.readiness(applicationId) });
    },
  });
}

export function useSyncChecklistRequirements(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => syncChecklistRequirements(applicationId),
    onSuccess: (data) => {
      queryClient.setQueryData(preparationKeys.checklist(applicationId), data);
      queryClient.setQueryData(preparationKeys.readiness(applicationId), data.readiness);
    },
  });
}
