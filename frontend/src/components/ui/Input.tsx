import React from "react";

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: string;
}

export const Input: React.FC<InputProps> = ({
  label,
  error,
  id,
  className = "",
  ...props
}) => {
  const generatedId = React.useId();
  const inputId = id || props.name || generatedId;
  return (
    <div className="input-group">
      {label && <label htmlFor={inputId} className="input-label">{label}</label>}
      <input id={inputId} className={`input-field ${error ? "input-error" : ""} ${className}`} {...props} />
      {error && <span className="input-error-text">{error}</span>}
    </div>
  );
};
