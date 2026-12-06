import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createInterview,
  deleteInterview,
  listInterviews,
  updateInterview,
} from "../../api/interviews";
import type { InterviewCreate, InterviewUpdate } from "../../types/api";
import { applicationKeys } from "./hooks";
import { notificationKeys, reminderKeys } from "../notifications/hooks";

export const interviewKeys = {
  all: ["interviews"] as const,
  list: () => [...interviewKeys.all, "list"] as const,
};

export function useInterviews(enabled = true) {
  return useQuery({
    queryKey: interviewKeys.list(),
    queryFn: () => listInterviews(),
    enabled,
  });
}

export function useCreateInterview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: InterviewCreate) => createInterview(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: interviewKeys.all });
      queryClient.invalidateQueries({ queryKey: applicationKeys.all });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
    },
  });
}

export function useUpdateInterview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: InterviewUpdate }) =>
      updateInterview(id, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: interviewKeys.all });
      queryClient.invalidateQueries({ queryKey: applicationKeys.all });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
    },
  });
}

export function useDeleteInterview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteInterview(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: interviewKeys.all });
      queryClient.invalidateQueries({ queryKey: applicationKeys.all });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
    },
  });
}
