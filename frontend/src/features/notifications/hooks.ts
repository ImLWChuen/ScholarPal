import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  deleteNotification,
  EmailPreferencesUpdateDto,
  getEmailPreferences,
  listNotifications,
  updateEmailPreferences,
  updateNotification,
} from "../../api/notifications";
import { cancelReminder, createReminder, listReminders } from "../../api/reminders";
import type { ReminderCreateRequest } from "../../types/api";

export const notificationKeys = {
  all: ["notifications"] as const,
  list: () => [...notificationKeys.all, "list"] as const,
  emailPreferences: () => [...notificationKeys.all, "emailPreferences"] as const,
};

export const reminderKeys = {
  all: ["reminders"] as const,
  list: (includeSent = true) => [...reminderKeys.all, "list", includeSent] as const,
};

export function useNotifications(enabled = true) {
  return useQuery({
    queryKey: notificationKeys.list(),
    queryFn: () => listNotifications(),
    enabled,
  });
}

export function useMarkNotificationRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, isRead = true }: { id: string; isRead?: boolean }) =>
      updateNotification(id, { is_read: isRead }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
    },
  });
}

export function useDeleteNotification() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteNotification(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
    },
  });
}

export function useReminders(includeSent = true, enabled = true) {
  return useQuery({
    queryKey: reminderKeys.list(includeSent),
    queryFn: () => listReminders(includeSent),
    enabled,
  });
}

export function useCreateReminder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ReminderCreateRequest) => createReminder(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
      queryClient.invalidateQueries({ queryKey: notificationKeys.all });
    },
  });
}

export function useCancelReminder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => cancelReminder(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: reminderKeys.all });
    },
  });
}

export function useEmailPreferences(enabled = true) {
  return useQuery({
    queryKey: notificationKeys.emailPreferences(),
    queryFn: () => getEmailPreferences(),
    enabled,
  });
}

export function useUpdateEmailPreferences() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: EmailPreferencesUpdateDto) => updateEmailPreferences(payload),
    onMutate: async () => {
      await queryClient.cancelQueries({ queryKey: notificationKeys.emailPreferences() });
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(notificationKeys.emailPreferences(), updated);
    },
  });
}
