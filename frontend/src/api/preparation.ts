import { apiClient } from "./client";
import type {
  ApplicationChecklistRead,
  ApplicationCreateRequest,
  ApplicationRead,
  ApplicationStage,
  DocumentChecklistItemCreateRequest,
  DocumentChecklistItemRead,
  DocumentChecklistItemUpdate,
  DocumentReadinessRead,
} from "../types/api";

export async function listMyApplications(skip = 0, limit = 100): Promise<ApplicationRead[]> {
  return apiClient<ApplicationRead[]>(`/api/v1/applications?skip=${skip}&limit=${limit}`);
}

export async function createApplication(
  scholarshipId: string,
  stage?: ApplicationStage
): Promise<ApplicationRead> {
  const payload: ApplicationCreateRequest = {
    scholarship_id: scholarshipId,
    ...(stage ? { stage } : {}),
  };
  return apiClient<ApplicationRead>("/api/v1/applications", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getApplicationChecklist(
  applicationId: string
): Promise<ApplicationChecklistRead> {
  return apiClient<ApplicationChecklistRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist`
  );
}

export async function getApplicationReadiness(
  applicationId: string
): Promise<DocumentReadinessRead> {
  return apiClient<DocumentReadinessRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/readiness`
  );
}

export async function createChecklistItem(
  applicationId: string,
  payload: DocumentChecklistItemCreateRequest
): Promise<DocumentChecklistItemRead> {
  return apiClient<DocumentChecklistItemRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function updateChecklistItem(
  applicationId: string,
  itemId: string,
  payload: DocumentChecklistItemUpdate
): Promise<DocumentChecklistItemRead> {
  return apiClient<DocumentChecklistItemRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist/${encodeURIComponent(itemId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function deleteChecklistItem(
  applicationId: string,
  itemId: string
): Promise<void> {
  await apiClient<{ message: string }>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist/${encodeURIComponent(itemId)}`,
    {
      method: "DELETE",
    }
  );
}

export async function syncChecklistRequirements(
  applicationId: string
): Promise<ApplicationChecklistRead> {
  return apiClient<ApplicationChecklistRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist/sync`,
    {
      method: "POST",
    }
  );
}
