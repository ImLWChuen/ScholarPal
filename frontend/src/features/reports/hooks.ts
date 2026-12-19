import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createSupportReport,
  deleteMyReport,
  listAdminReports,
  listMyReports,
  updateAdminReport,
} from "../../api/reports";
import type { SupportReportAdminUpdate, SupportReportCreateRequest } from "../../types/api";

export const reportKeys = {
  all: ["support-reports"] as const,
  mine: () => [...reportKeys.all, "mine"] as const,
  admin: (status = "all") => [...reportKeys.all, "admin", status] as const,
};

export function useMyReports(enabled = true) {
  return useQuery({
    queryKey: reportKeys.mine(),
    queryFn: listMyReports,
    enabled,
  });
}

export function useCreateSupportReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: SupportReportCreateRequest) => createSupportReport(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: reportKeys.all });
    },
  });
}

export function useDeleteSupportReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (reportId: string) => deleteMyReport(reportId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: reportKeys.all });
    },
  });
}

export function useAdminReports(statusFilter = "all", enabled = true) {
  return useQuery({
    queryKey: reportKeys.admin(statusFilter),
    queryFn: () => listAdminReports(statusFilter),
    enabled,
  });
}

export function useUpdateAdminReport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      reportId,
      payload,
    }: {
      reportId: string;
      payload: SupportReportAdminUpdate;
    }) => updateAdminReport(reportId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: reportKeys.all });
    },
  });
}
