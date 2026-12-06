import { apiClient } from "./client";
import { getApplicationReadiness, listApplications } from "./applications";
import type {
  ApplicationChecklistRead,
  DocumentChecklistItemCreateRequest,
  DocumentChecklistItemRead,
  DocumentChecklistItemUpdate,
} from "../types/api";

export { getApplicationReadiness };
export const listMyApplications = listApplications;

export async function getApplicationChecklist(
  applicationId: string
): Promise<ApplicationChecklistRead> {
  return apiClient<ApplicationChecklistRead>(
    `/api/v1/applications/${encodeURIComponent(applicationId)}/checklist`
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
