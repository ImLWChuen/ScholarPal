import { apiClient } from "./client";
import type {
  ApplicationTaskCreate,
  ApplicationTaskRead,
  ApplicationTaskUpdate,
} from "../types/api";

export async function listTasks(applicationId?: string): Promise<ApplicationTaskRead[]> {
  const qs = applicationId
    ? `?application_id=${encodeURIComponent(applicationId)}`
    : "";
  return apiClient<ApplicationTaskRead[]>(`/api/v1/tasks${qs}`);
}

export async function createTask(payload: ApplicationTaskCreate): Promise<ApplicationTaskRead> {
  return apiClient<ApplicationTaskRead>("/api/v1/tasks", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateTask(
  taskId: string,
  payload: ApplicationTaskUpdate
): Promise<ApplicationTaskRead> {
  return apiClient<ApplicationTaskRead>(`/api/v1/tasks/${encodeURIComponent(taskId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteTask(taskId: string): Promise<{ message: string }> {
  return apiClient<{ message: string }>(`/api/v1/tasks/${encodeURIComponent(taskId)}`, {
    method: "DELETE",
  });
}
