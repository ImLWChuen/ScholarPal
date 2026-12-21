import React from "react";
import type { WhatIfDiffBlock } from "../../types/api";

interface WhatIfDiffCardProps {
  block: WhatIfDiffBlock;
}

export const WhatIfDiffCard: React.FC<WhatIfDiffCardProps> = ({ block }) => {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.55rem", marginTop: "0.45rem" }}>
      <p className="simulation-banner">
        {block.banner || "Hypothetical: nothing was saved."}
      </p>

      {(block.items ?? []).map((item, idx) => {
        const title = String(item.title ?? item.scholarship_id ?? `Scholarship ${idx + 1}`);
        const before = String(item.before ?? "Unknown");
        const after = String(item.after ?? "Unknown");
        return (
          <div key={`${title}-${idx}`} className="lg-task-row" style={{ flexDirection: "column", gap: "0.25rem" }}>
            <strong>{title}</strong>
            <span className="text-sm">
              {before} → <strong>{after}</strong>
            </span>
            {typeof item.explanation === "string" && item.explanation && (
              <span className="text-sm">{item.explanation}</span>
            )}
          </div>
        );
      })}

      {block.summary && <p className="eligibility-unchanged">{block.summary}</p>}
      {block.truncated && (
        <p className="eligibility-muted">Some results were omitted due to scope display limits.</p>
      )}
    </div>
  );
};
