import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createApplication,
  deleteApplication,
  getApplicationById,
  getApplicationReadiness,
  listApplications,
  updateApplication,
} from "../../api/applications";
import type { ApplicationCreateRequest, ApplicationUpdate } from "../../types/api";
import { notificationKeys, reminderKeys } from "../notifications/hooks";
import { taskKeys } from "./taskHooks";

export const applicationKeys = {
  all: ["applications"] as const,
  list: () => [...applicationKeys.all, "list"] as const,
  detail: (id: string) => [...applicationKeys.all, "detail", id] as const,
  checklist: (id: string) => [...applicationKeys.all, id, "checklist"] as const,
  readiness: (id: string) => [...applicationKeys.all, id, "readiness"] as const,
};

export function useApplications(enabled = true) {
  return useQuery({
    queryKey: applicationKeys.list(),
    queryFn: () => listApplications(),
    enabled,
  });
}

export function useApplication(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: applicationKeys.detail(id ?? ""),
    queryFn: () => getApplicationById(id!),
    enabled: Boolean(id) && enabled,
  });
}

export function useCreateApplication() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ApplicationCreateRequest) => createApplication(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
      queryClient.invalidateQueries({ queryKey: taskKeys.all });
    },
  });
}

export function useUpdateApplication() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: ApplicationUpdate }) =>
      updateApplication(id, payload),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.setQueryData(applicationKeys.detail(updated.id), updated);
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
    },
  });
}

export function useDeleteApplication() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteApplication(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: applicationKeys.list() });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
      queryClient.invalidateQueries({ queryKey: taskKeys.all });
    },
  });
}

export function useApplicationReadiness(applicationId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: applicationKeys.readiness(applicationId ?? ""),
    queryFn: () => getApplicationReadiness(applicationId!),
    enabled: Boolean(applicationId) && enabled,
  });
}
