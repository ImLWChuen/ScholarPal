import React from "react";
import { AlertCircle, CheckCircle2, CircleHelp } from "lucide-react";
import { Badge } from "../../components/ui";
import type { EligibilityCardBlock } from "../../types/api";

interface EligibilityCardProps {
  block: EligibilityCardBlock;
}

export const EligibilityCard: React.FC<EligibilityCardProps> = ({ block }) => {
  const verdict = block.overall_label || block.overall_result || "Needs clarification";
  const lowerVerdict = verdict.toLowerCase();
  const variant = lowerVerdict.includes("does not")
    ? "danger"
    : lowerVerdict.includes("meets")
      ? "success"
      : "warning";

  return (
    <div className="eligibility-result-card" style={{ marginTop: "0.5rem" }}>
      <div className="eligibility-card-heading">
        <div>
          <p className="eligibility-eyebrow">Eligibility check</p>
          <h4 style={{ margin: 0 }}>{block.scholarship_title || block.scholarship_id}</h4>
          {block.overall_reason && (
            <p className="text-muted text-sm" style={{ margin: "0.2rem 0 0" }}>
              {block.overall_reason}
            </p>
          )}
        </div>
        <Badge variant={variant}>{verdict}</Badge>
      </div>

      {block.deadline_note && (
        <p className="text-muted text-sm" style={{ margin: "0.45rem 0 0" }}>
          {block.deadline_note}
        </p>
      )}

      {block.requirements && block.requirements.length > 0 && (
        <ul className="requirement-list">
          {block.requirements.map((item: Record<string, unknown>, idx: number) => {
            const state = String(item.outcome ?? item.state ?? "unresolved");
            const name = String(
              item.name ??
                item.criterion_name ??
                item.criterion ??
                item.requirement_key ??
                `Criterion ${idx + 1}`
            );
            const rawExplanation = item.reason ?? item.explanation;
            const explanation = rawExplanation ? String(rawExplanation) : null;
            const excerpt = item.source_excerpt ? String(item.source_excerpt) : null;
            return (
              <li key={`${name}-${idx}`}>
                <div className="requirement-state">
                  {state === "satisfied" ? (
                    <CheckCircle2 aria-hidden="true" />
                  ) : state === "unmet" ? (
                    <AlertCircle aria-hidden="true" />
                  ) : (
                    <CircleHelp aria-hidden="true" />
                  )}
                  <strong>{name}</strong>
                  <span>{String(item.state_label ?? state.replaceAll("_", " "))}</span>
                </div>
                {explanation && <p>{explanation}</p>}
                {excerpt && (
                  <details>
                    <summary>View source excerpt</summary>
                    <blockquote>{excerpt}</blockquote>
                  </details>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {block.disclaimer && <p className="eligibility-disclaimer">{block.disclaimer}</p>}
    </div>
  );
};
