import { apiClient } from "./client";
import type { ReminderCreateRequest, ReminderRead } from "../types/api";

export async function listReminders(
  includeSent = true,
  skip = 0,
  limit = 100
): Promise<ReminderRead[]> {
  return apiClient<ReminderRead[]>(
    `/api/v1/reminders?include_sent=${includeSent}&skip=${skip}&limit=${limit}`
  );
}

export async function createReminder(payload: ReminderCreateRequest): Promise<ReminderRead> {
  return apiClient<ReminderRead>("/api/v1/reminders", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function cancelReminder(id: string): Promise<void> {
  await apiClient<{ message: string }>(`/api/v1/reminders/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}
