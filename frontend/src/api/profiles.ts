import { ApiError, apiClient } from "./client";
import type {
  ProfileChangeCancelResponse,
  ProfileChangeConfirmResponse,
  ProfileChangeProposalRead,
  ProfileChangeProposalRequest,
  ProfileChangeProposalResponse,
  SimulationOverrides,
  StudentProfileCreateRequest,
  StudentProfileRead,
  StudentProfileSupplementaryUpdate,
} from "../types/api";

export interface ParsedApiError {
  status?: number;
  code?: string;
  message: string;
}

export function parseProfileApiError(err: unknown): ParsedApiError {
  if (err instanceof ApiError) {
    const details = err.details as
      | { detail?: { code?: string; message?: string } | string; code?: string; message?: string }
      | undefined;

    if (details && typeof details === "object") {
      if (details.detail && typeof details.detail === "object") {
        return {
          status: err.status,
          code: details.detail.code,
          message: details.detail.message || err.message,
        };
      }
      if (typeof details.code === "string" || typeof details.message === "string") {
        return {
          status: err.status,
          code: details.code,
          message: details.message || err.message,
        };
      }
    }
    return { status: err.status, message: err.message };
  }

  if (err instanceof Error) {
    return { message: err.message };
  }

  return { message: "An unexpected error occurred." };
}

/**
 * Fetch the authenticated student's profile.
 * Returns null when the backend responds with 404 (no profile created yet).
 */
export async function getMyProfile(): Promise<StudentProfileRead | null> {
  try {
    return await apiClient<StudentProfileRead>("/api/v1/profiles/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      return null;
    }
    throw err;
  }
}

export async function createMyProfile(
  payload: StudentProfileCreateRequest
): Promise<StudentProfileRead> {
  return apiClient<StudentProfileRead>("/api/v1/profiles", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateMySupplementaryProfile(
  payload: StudentProfileSupplementaryUpdate
): Promise<StudentProfileRead> {
  return apiClient<StudentProfileRead>("/api/v1/profiles/me/supplementary", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function createProfileChangeProposal(
  overrides: SimulationOverrides
): Promise<ProfileChangeProposalResponse> {
  const body: ProfileChangeProposalRequest = { overrides };
  return apiClient<ProfileChangeProposalResponse>("/api/v1/eligibility/profile-changes", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function getProfileChangeProposal(
  proposalId: string
): Promise<ProfileChangeProposalRead> {
  return apiClient<ProfileChangeProposalRead>(
    `/api/v1/eligibility/profile-changes/${encodeURIComponent(proposalId)}`
  );
}

export async function confirmProfileChangeProposal(
  proposalId: string
): Promise<ProfileChangeConfirmResponse> {
  return apiClient<ProfileChangeConfirmResponse>(
    `/api/v1/eligibility/profile-changes/${encodeURIComponent(proposalId)}/confirm`,
    { method: "POST" }
  );
}

export async function cancelProfileChangeProposal(
  proposalId: string
): Promise<ProfileChangeCancelResponse> {
  return apiClient<ProfileChangeCancelResponse>(
    `/api/v1/eligibility/profile-changes/${encodeURIComponent(proposalId)}/cancel`,
    { method: "POST" }
  );
}

export async function deleteMyProfile(): Promise<{ message: string }> {
  return apiClient<{ message: string }>("/api/v1/profiles/me", {
    method: "DELETE",
  });
}
