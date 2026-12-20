import React from "react";

export interface ChipOption {
  label: string;
  message?: string;
  value?: string;
}

interface ClarificationChipsProps {
  options: Record<string, string>[];
  disabled?: boolean;
  onSelect: (option: Record<string, string>) => void;
}

export const ClarificationChips: React.FC<ClarificationChipsProps> = ({
  options,
  disabled = false,
  onSelect,
}) => {
  if (!options || options.length === 0) return null;
  return (
    <div className="lg-chat-chips" role="group" aria-label="Suggested clarifications">
      {options.map((option, idx) => {
        const label = option.label || option.title || option.message || option.value || `Option ${idx + 1}`;
        return (
          <button
            key={`${label}-${idx}`}
            type="button"
            className="lg-chat-chip"
            disabled={disabled}
            onClick={() => onSelect(option)}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
};
