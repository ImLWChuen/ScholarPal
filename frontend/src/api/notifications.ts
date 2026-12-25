import { apiClient } from "./client";
import type {
  NotificationCreate,
  NotificationRead,
  NotificationUpdate,
} from "../types/api";

export interface EmailPreferencesDto {
  email_enabled: boolean;
  new_scholarships_digest: boolean;
  scholarship_updates: boolean;
  interview_alerts: boolean;
  deadline_reminders: boolean;
  offer_alerts: boolean;
  support_report_updates: boolean;
  admin_crawler_digest: boolean;
  admin_source_alerts: boolean;
  admin_support_reports: boolean;
  updated_at: string | null;
}

export type EmailPreferencesUpdateDto = Partial<
  Omit<EmailPreferencesDto, "updated_at">
>;

export interface EmailUnsubscribeResponseDto {
  unsubscribed: boolean;
  category: string;
  message: string;
}

export async function listNotifications(skip = 0, limit = 100): Promise<NotificationRead[]> {
  return apiClient<NotificationRead[]>(`/api/v1/notifications?skip=${skip}&limit=${limit}`);
}

export async function getNotificationById(id: string): Promise<NotificationRead> {
  return apiClient<NotificationRead>(`/api/v1/notifications/${encodeURIComponent(id)}`);
}

export async function createNotification(payload: NotificationCreate): Promise<NotificationRead> {
  return apiClient<NotificationRead>("/api/v1/notifications", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateNotification(
  id: string,
  payload: NotificationUpdate
): Promise<NotificationRead> {
  return apiClient<NotificationRead>(`/api/v1/notifications/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteNotification(id: string): Promise<void> {
  await apiClient<{ message: string }>(`/api/v1/notifications/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export async function getEmailPreferences(): Promise<EmailPreferencesDto> {
  return apiClient<EmailPreferencesDto>("/api/v1/notifications/preferences");
}

export async function updateEmailPreferences(
  payload: EmailPreferencesUpdateDto
): Promise<EmailPreferencesDto> {
  return apiClient<EmailPreferencesDto>("/api/v1/notifications/preferences", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function unsubscribeEmailByToken(
  token: string
): Promise<EmailUnsubscribeResponseDto> {
  return apiClient<EmailUnsubscribeResponseDto>(
    `/api/v1/notifications/unsubscribe?token=${encodeURIComponent(token)}`,
    {
      method: "POST",
      skipAuthRefresh: true,
    }
  );
}
