import React, { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Info, MessageSquare, RotateCcw, Send } from "lucide-react";
import { deleteChatSession, getChatStatus, sendChatMessage } from "../../api/chat";
import { ApiError } from "../../api/client";
import {
  cancelProfileChangeProposal,
  confirmProfileChangeProposal,
} from "../../api/profiles";
import { Badge, Button } from "../../components/ui";
import { applicationKeys } from "../applications/hooks";
import { taskKeys } from "../applications/taskHooks";
import { comparisonKeys } from "../comparison/hooks";
import { notificationKeys } from "../notifications/hooks";
import { eligibilityKeys, profileKeys } from "../profile/hooks";
import type {
  ChatMessageResponse,
  ClarificationBlock,
  EligibilityCardBlock,
  NoticeBlock,
  ProposalCardBlock,
  TextBlock,
  WhatIfDiffBlock,
} from "../../types/api";
import { ClarificationChips } from "./ClarificationChips";
import { EligibilityCard } from "./EligibilityCard";
import { ProposalCard } from "./ProposalCard";
import { WhatIfDiffCard } from "./WhatIfDiffCard";

interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  text?: string;
  blocks?: ChatMessageResponse["blocks"];
  quickReplies?: Record<string, string>[];
}

interface ChatAssistantPanelProps {
  profileMissing: boolean;
}

export const ChatAssistantPanel: React.FC<ChatAssistantPanelProps> = ({ profileMissing }) => {
  const queryClient = useQueryClient();
  const resetGenRef = useRef(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [chatError, setChatError] = useState<string | null>(null);
  const [resolvedProposals, setResolvedProposals] = useState<
    Record<string, "confirmed" | "cancelled">
  >({});

  const statusQuery = useQuery({
    queryKey: ["chat", "status"],
    queryFn: getChatStatus,
    retry: false,
    staleTime: 60_000,
  });

  const sendMutation = useMutation({
    mutationFn: async (vars: {
      payload: Parameters<typeof sendChatMessage>[0];
      gen: number;
    }) => sendChatMessage(vars.payload),
    onSuccess: (res, vars) => {
      if (vars.gen !== resetGenRef.current) {
        return;
      }
      setSessionId(res.session_id);
      setChatError(null);
      setTurns((prev) => [
        ...prev,
        {
          id: `asst-${Date.now()}`,
          role: "assistant",
          blocks: res.blocks,
          quickReplies: res.quick_replies ?? [],
        },
      ]);
    },
    onError: (err, vars) => {
      if (vars.gen !== resetGenRef.current) {
        return;
      }
      if (err instanceof ApiError) {
        setChatError(err.message);
      } else {
        setChatError("Assistant could not process your request right now.");
      }
    },
  });

  const confirmProposalMutation = useMutation({
    mutationFn: confirmProfileChangeProposal,
    onSuccess: async (_data, proposalId) => {
      setResolvedProposals((prev) => ({ ...prev, [proposalId]: "confirmed" }));
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: profileKeys.all }),
        queryClient.invalidateQueries({ queryKey: eligibilityKeys.all }),
        queryClient.invalidateQueries({ queryKey: applicationKeys.all }),
        queryClient.invalidateQueries({ queryKey: notificationKeys.all }),
        queryClient.invalidateQueries({ queryKey: taskKeys.all }),
        queryClient.invalidateQueries({ queryKey: comparisonKeys.all }),
      ]);
    },
    onError: (err) => {
      setChatError(err instanceof ApiError ? err.message : "Could not confirm proposal.");
    },
  });

  const cancelProposalMutation = useMutation({
    mutationFn: cancelProfileChangeProposal,
    onSuccess: (_data, proposalId) => {
      setResolvedProposals((prev) => ({ ...prev, [proposalId]: "cancelled" }));
    },
    onError: (err) => {
      setChatError(err instanceof ApiError ? err.message : "Could not cancel proposal.");
    },
  });

  const statusError = statusQuery.isError && !statusQuery.data;
  const chatEnabled = Boolean(statusQuery.data?.enabled);
  const assistantAvailable = statusQuery.data?.assistant_available !== false;
  const warmingUp = Boolean(statusQuery.data?.warming_up);
  const externalLlmAllowed = Boolean(statusQuery.data?.external_llm_allowed);

  const submitMessage = (messageText: string) => {
    const trimmed = messageText.trim();
    if (!trimmed || sendMutation.isPending || !chatEnabled || profileMissing) return;
    const gen = resetGenRef.current;
    setChatError(null);
    setTurns((prev) => [...prev, { id: `usr-${Date.now()}`, role: "user", text: trimmed }]);
    setInput("");
    sendMutation.mutate({ payload: { session_id: sessionId, message: trimmed }, gen });
  };

  const handleReset = async () => {
    resetGenRef.current += 1;
    const currentSessionId = sessionId;
    setSessionId(null);
    setTurns([]);
    setChatError(null);
    if (currentSessionId) {
      try {
        await deleteChatSession(currentSessionId);
      } catch {
        // Ignore cleanup errors
      }
    }
  };

  return (
    <section className="lg-chat-panel" aria-label="Conversational eligibility assistant">
      <div className="eligibility-card-heading" style={{ marginBottom: 0 }}>
        <div>
          <p className="eligibility-eyebrow">Optional Conversational Assistant</p>
          <h2 style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", margin: 0 }}>
            <MessageSquare size={18} aria-hidden="true" />
            Ask about Eligibility &amp; What-If Scenarios
          </h2>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
          {statusQuery.isLoading ? (
            <Badge variant="neutral">Checking status…</Badge>
          ) : statusError ? (
            <Badge variant="warning">Status unavailable</Badge>
          ) : !chatEnabled ? (
            <Badge variant="neutral">Disabled by server config</Badge>
          ) : warmingUp ? (
            <Badge variant="warning">Warming up…</Badge>
          ) : !assistantAvailable ? (
            <Badge variant="warning">Fast-path only</Badge>
          ) : (
            <Badge variant="success">Available</Badge>
          )}
          {turns.length > 0 && (
            <Button type="button" size="sm" variant="outline" onClick={() => void handleReset()}>
              <RotateCcw size={13} style={{ marginRight: 4 }} /> Reset
            </Button>
          )}
        </div>
      </div>

      {externalLlmAllowed && chatEnabled && (
        <p className="eligibility-muted" style={{ display: "flex", alignItems: "center", gap: "0.4rem", margin: 0 }}>
          <Info size={14} aria-hidden="true" />
          Messages may be parsed by an external AI service to identify attributes; eligibility
          verdicts always come from ScholarPal&apos;s deterministic rules and never modify your profile
          without explicit confirmation.
        </p>
      )}

      {statusError ? (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <p className="eligibility-muted" style={{ margin: 0 }}>
            Unable to check conversational assistant availability right now. You can still use the
            structured What-If builder above.
          </p>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void statusQuery.refetch()}
          >
            <RotateCcw size={13} style={{ marginRight: 4 }} /> Retry
          </Button>
        </div>
      ) : !chatEnabled && !statusQuery.isLoading ? (
        <p className="eligibility-muted" style={{ margin: 0 }}>
          The conversational assistant is currently turned off in this environment
          (<code>CHAT_ENABLED=false</code>). Use the structured What-If builder above; it runs the
          exact same deterministic eligibility rules.
        </p>
      ) : (
        <>
          {turns.length === 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
              <p className="eligibility-muted" style={{ margin: 0 }}>
                Try asking a natural-language question (English or Bahasa Melayu):
              </p>
              <ClarificationChips
                disabled={sendMutation.isPending || profileMissing}
                options={[
                  { label: "Show open scholarships" },
                  { label: "Check all scholarships" },
                  { label: "What if my CGPA increases to 3.85?" },
                  { label: "Check my saved scholarships" },
                  { label: "What if household income is RM 4500?" },
                ]}
                onSelect={(opt) => submitMessage(opt.label)}
              />
            </div>
          )}

          {turns.length > 0 && (
            <div className="lg-chat-messages">
              {turns.map((turn) =>
                turn.role === "user" ? (
                  <div key={turn.id} className="lg-chat-bubble is-user">
                    {turn.text}
                  </div>
                ) : (
                  <div key={turn.id} className="lg-chat-bubble is-assistant">
                    {(turn.blocks ?? []).map((rawBlock, idx) => {
                      const block = rawBlock as
                        | TextBlock
                        | NoticeBlock
                        | ClarificationBlock
                        | EligibilityCardBlock
                        | WhatIfDiffBlock
                        | ProposalCardBlock;
                      const bType = block.type;
                      if (bType === "text" && "text" in block) {
                        return (
                          <p key={idx} style={{ margin: "0 0 0.4rem" }}>
                            {block.text}
                          </p>
                        );
                      }
                      if (bType === "notice" && "text" in block) {
                        return (
                          <p key={idx} className="eligibility-muted" style={{ margin: "0.3rem 0" }}>
                            {block.text}
                          </p>
                        );
                      }
                      if (bType === "clarification" && "text" in block) {
                        const cBlock = block as ClarificationBlock;
                        return (
                          <div key={idx}>
                            <p style={{ margin: "0 0 0.35rem" }}>{cBlock.text}</p>
                            <ClarificationChips
                              options={cBlock.options ?? []}
                              disabled={sendMutation.isPending}
                              onSelect={(opt) =>
                                submitMessage(opt.message || opt.label || opt.value || "")
                              }
                            />
                          </div>
                        );
                      }
                      if (bType === "eligibility_card") {
                        return <EligibilityCard key={idx} block={block as EligibilityCardBlock} />;
                      }
                      if (bType === "whatif_diff") {
                        return <WhatIfDiffCard key={idx} block={block as WhatIfDiffBlock} />;
                      }
                      if (bType === "proposal_card") {
                        const pBlock = block as ProposalCardBlock;
                        return (
                          <ProposalCard
                            key={idx}
                            block={pBlock}
                            busy={
                              confirmProposalMutation.isPending || cancelProposalMutation.isPending
                            }
                            resolvedStatus={resolvedProposals[pBlock.proposal_id] ?? null}
                            onConfirm={(pid) => confirmProposalMutation.mutate(pid)}
                            onCancel={(pid) => cancelProposalMutation.mutate(pid)}
                          />
                        );
                      }
                      return null;
                    })}

                    {turn.quickReplies && turn.quickReplies.length > 0 && (
                      <ClarificationChips
                        options={turn.quickReplies}
                        disabled={sendMutation.isPending}
                        onSelect={(opt) =>
                          submitMessage(opt.message || opt.label || opt.value || "")
                        }
                      />
                    )}
                  </div>
                )
              )}
            </div>
          )}

          {chatError && (
            <p className="eligibility-muted" style={{ color: "#b91c1c", margin: 0 }}>
              {chatError}
            </p>
          )}

          <form
            className="lg-chat-composer"
            onSubmit={(e) => {
              e.preventDefault();
              submitMessage(input);
            }}
          >
            <input
              type="text"
              className="input-field"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={sendMutation.isPending || profileMissing}
              placeholder={
                profileMissing
                  ? "Create your student profile first to use the assistant"
                  : "Ask e.g. 'What if my CGPA is 3.85?' or 'Update my income to RM 5000'"
              }
              aria-label="Message eligibility assistant"
            />
            <Button
              type="submit"
              size="sm"
              variant="primary"
              disabled={!input.trim() || sendMutation.isPending || profileMissing}
            >
              <Send size={14} style={{ marginRight: 5 }} />
              {sendMutation.isPending ? "Sending..." : "Send"}
            </Button>
          </form>
        </>
      )}
    </section>
  );
};
