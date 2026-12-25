import React, { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Info, MessageSquare, RotateCcw, Send } from "lucide-react";
import { deleteChatSession, sendChatMessage } from "../../api/chat";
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
  ChatStatusResponse,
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
  status: ChatStatusResponse;
}

export const ChatAssistantPanel: React.FC<ChatAssistantPanelProps> = ({ profileMissing, status }) => {
  const queryClient = useQueryClient();
  const resetGenRef = useRef(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [chatError, setChatError] = useState<string | null>(null);
  const [sessionResetNotice, setSessionResetNotice] = useState<string | null>(null);
  const [resolvedProposals, setResolvedProposals] = useState<
    Record<string, "confirmed" | "cancelled">
  >({});

  const messagesRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const log = messagesRef.current;
    const latest = log?.lastElementChild;
    if (!log || !latest) return;
    // Keep the start of a long reply visible without moving the outer page.
    log.scrollTop += latest.getBoundingClientRect().top - log.getBoundingClientRect().top;
  }, [turns]);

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
      setSessionResetNotice(
        res.session_reset
          ? "Your previous chat session expired after idle time. Started a fresh session."
          : null,
      );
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

  const submitMessage = (messageText: string) => {
    const trimmed = messageText.trim();
    if (!trimmed || sendMutation.isPending || !status.enabled || profileMissing) return;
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
    setSessionResetNotice(null);
    if (currentSessionId) {
      try {
        await deleteChatSession(currentSessionId);
      } catch {
        // Ignore cleanup errors
      }
    }
  };

  return (
    <section id="scholarpal-chat" className="lg-chat-panel" aria-label="Conversational eligibility assistant">
      <div className="eligibility-card-heading" style={{ marginBottom: 0 }}>
        <div>
          <p className="eligibility-eyebrow">ScholarPal Assistant</p>
          <h2 style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", margin: 0 }}>
            <MessageSquare size={18} aria-hidden="true" />
            Scholarship chat
          </h2>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
          {status.warming_up ? (
            <Badge variant="warning">Starting up</Badge>
          ) : status.assistant_available === false ? (
            <Badge variant="warning">Limited availability</Badge>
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

      {status.external_llm_allowed && (
        <p className="eligibility-muted" style={{ display: "flex", alignItems: "center", gap: "0.4rem", margin: 0 }}>
          <Info size={14} aria-hidden="true" />
          Messages may be parsed by an external AI service to identify attributes; eligibility
          verdicts always come from ScholarPal&apos;s deterministic rules and never modify your profile
          without explicit confirmation.
        </p>
      )}

      {turns.length === 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
          <p className="eligibility-muted" style={{ margin: 0 }}>
            Hi! I can check a scholarship, explain its requirements or try a what-if with you. You can ask in English or Bahasa Melayu.
          </p>
          <ClarificationChips
            disabled={sendMutation.isPending || profileMissing}
            options={[
              { label: "Show open scholarships" },
              { label: "Check all scholarships" },
              { label: "What if my CGPA increases to 3.85?" },
              { label: "Check my saved scholarships" },
              { label: "How do I apply?" },
            ]}
            onSelect={(opt) => submitMessage(opt.label)}
          />
        </div>
      )}

      {turns.length > 0 && (
        <div ref={messagesRef} className="lg-chat-messages" role="log" aria-label="Chat messages">
          {turns.map((turn, index) =>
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
                          options={index === turns.length - 1 ? (cBlock.options ?? []) : []}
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

                {index === turns.length - 1 && turn.quickReplies && turn.quickReplies.length > 0 && (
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

      {sessionResetNotice && (
        <p
          className="eligibility-muted"
          role="status"
          style={{ display: "flex", alignItems: "center", gap: "0.4rem", margin: 0 }}
        >
          <Info size={14} aria-hidden="true" />
          {sessionResetNotice}
        </p>
      )}
      {sendMutation.isPending && (
        <p className="eligibility-muted" role="status">ScholarPal is working on your question...</p>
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
          id="scholarpal-message"
          className="input-field"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={profileMissing}
          placeholder={
            profileMissing
              ? "Create your student profile first to use the assistant"
              : "Ask about a scholarship..."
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
    </section>
  );
};
