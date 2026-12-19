import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createTask, deleteTask, listTasks, updateTask } from "../../api/tasks";
import type { ApplicationTaskCreate, ApplicationTaskUpdate } from "../../types/api";

export const taskKeys = {
  all: ["tasks"] as const,
  list: (applicationId?: string) => ["tasks", "list", applicationId ?? "all"] as const,
};

export function useTasks(applicationId?: string, enabled = true) {
  return useQuery({
    queryKey: taskKeys.list(applicationId),
    queryFn: () => listTasks(applicationId),
    enabled,
  });
}

export function useCreateTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ApplicationTaskCreate) => createTask(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskKeys.all });
    },
  });
}

export function useUpdateTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ taskId, payload }: { taskId: string; payload: ApplicationTaskUpdate }) =>
      updateTask(taskId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskKeys.all });
    },
  });
}

export function useDeleteTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (taskId: string) => deleteTask(taskId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskKeys.all });
    },
  });
}
