import { apiClient } from "./client";
import type {
  ApplicationCreateRequest,
  ApplicationRead,
  ApplicationUpdate,
  DocumentReadinessRead,
} from "../types/api";

export async function listApplications(skip = 0, limit = 100): Promise<ApplicationRead[]> {
  return apiClient<ApplicationRead[]>(`/api/v1/applications?skip=${skip}&limit=${limit}`);
}

export async function getApplicationById(id: string): Promise<ApplicationRead> {
  return apiClient<ApplicationRead>(`/api/v1/applications/${encodeURIComponent(id)}`);
}

export async function createApplication(
  payload: ApplicationCreateRequest
): Promise<ApplicationRead> {
  return apiClient<ApplicationRead>("/api/v1/applications", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateApplication(
  id: string,
  payload: ApplicationUpdate
): Promise<ApplicationRead> {
  return apiClient<ApplicationRead>(`/api/v1/applications/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteApplication(id: string): Promise<void> {
  await apiClient<{ message: string }>(`/api/v1/applications/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function getApplicationReadiness(
  applicationId: string
): Promise<DocumentReadinessRead> {
  return apiClient<DocumentReadinessRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/readiness`
  );
}
