import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createChecklistItem,
  deleteChecklistItem,
  getApplicationChecklist,
  syncChecklistRequirements,
  updateChecklistItem,
} from "../../api/preparation";
import type {
  DocumentChecklistItemCreateRequest,
  DocumentChecklistItemUpdate,
} from "../../types/api";
import {
  applicationKeys,
  useApplicationReadiness,
  useApplications,
  useCreateApplication,
} from "../applications/hooks";

export const preparationKeys = applicationKeys;
export const useMyApplications = useApplications;
export { useApplicationReadiness, useCreateApplication };

export function useApplicationChecklist(applicationId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: applicationKeys.checklist(applicationId ?? ""),
    queryFn: () => getApplicationChecklist(applicationId!),
    enabled: Boolean(applicationId) && enabled,
  });
}

export function useCreateChecklistItem(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: DocumentChecklistItemCreateRequest) =>
      createChecklistItem(applicationId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: applicationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.readiness(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: applicationKeys.detail(applicationId) });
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
      queryClient.invalidateQueries({ queryKey: applicationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.readiness(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: applicationKeys.detail(applicationId) });
    },
  });
}

export function useDeleteChecklistItem(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: string) => deleteChecklistItem(applicationId, itemId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: applicationKeys.checklist(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.readiness(applicationId) });
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: applicationKeys.detail(applicationId) });
    },
  });
}

export function useSyncChecklistRequirements(applicationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => syncChecklistRequirements(applicationId),
    onSuccess: (data) => {
      queryClient.setQueryData(applicationKeys.checklist(applicationId), data);
      queryClient.setQueryData(applicationKeys.readiness(applicationId), data.readiness);
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: applicationKeys.detail(applicationId) });
    },
  });
}
