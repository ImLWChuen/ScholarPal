import { apiClient } from "./client";
import type {
  ChatMessageRequest,
  ChatMessageResponse,
  ChatStatusResponse,
} from "../types/api";

export async function getChatStatus(): Promise<ChatStatusResponse> {
  return apiClient<ChatStatusResponse>("/api/v1/chat/status");
}

export async function sendChatMessage(
  payload: ChatMessageRequest
): Promise<ChatMessageResponse> {
  return apiClient<ChatMessageResponse>("/api/v1/chat/messages", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteChatSession(sessionId: string): Promise<{ message?: string }> {
  return apiClient<{ message?: string }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" }
  );
}
