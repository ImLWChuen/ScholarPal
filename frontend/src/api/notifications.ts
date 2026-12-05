import { apiClient } from "./client";
import type {
  NotificationCreate,
  NotificationRead,
  NotificationUpdate,
} from "../types/api";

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
