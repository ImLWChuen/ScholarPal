import { apiClient } from "./client";
import type {
  ApplicationTaskCreate,
  ApplicationTaskRead,
  ApplicationTaskUpdate,
} from "../types/api";

const PAGE_SIZE = 100;
const MAX_PAGES = 20;

export async function listTasks(applicationId?: string): Promise<ApplicationTaskRead[]> {
  const all: ApplicationTaskRead[] = [];
  for (let pageIndex = 0; pageIndex < MAX_PAGES; pageIndex += 1) {
    const params = new URLSearchParams({
      skip: String(pageIndex * PAGE_SIZE),
      limit: String(PAGE_SIZE),
    });
    if (applicationId) {
      params.set("application_id", applicationId);
    }
    const page = await apiClient<ApplicationTaskRead[]>(`/api/v1/tasks?${params.toString()}`);
    all.push(...page);
    if (page.length < PAGE_SIZE) {
      break;
    }
  }
  return all;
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
