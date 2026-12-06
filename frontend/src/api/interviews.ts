import { apiClient } from "./client";
import type { InterviewCreate, InterviewRead, InterviewUpdate } from "../types/api";

export async function listInterviews(skip = 0, limit = 100): Promise<InterviewRead[]> {
  return apiClient<InterviewRead[]>(`/api/v1/interviews?skip=${skip}&limit=${limit}`);
}

export async function getInterviewById(id: string): Promise<InterviewRead> {
  return apiClient<InterviewRead>(`/api/v1/interviews/${encodeURIComponent(id)}`);
}

export async function createInterview(payload: InterviewCreate): Promise<InterviewRead> {
  return apiClient<InterviewRead>("/api/v1/interviews", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateInterview(
  id: string,
  payload: InterviewUpdate
): Promise<InterviewRead> {
  return apiClient<InterviewRead>(`/api/v1/interviews/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteInterview(id: string): Promise<void> {
  await apiClient<{ message: string }>(`/api/v1/interviews/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}
