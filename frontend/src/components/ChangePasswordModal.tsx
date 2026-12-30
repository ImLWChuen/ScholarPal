import React, { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Eye, EyeOff, KeyRound, X } from "lucide-react";
import { changeAccountPassword } from "../api/auth";
import { parseProfileApiError } from "../api/profiles";
import { Button, ModalPortal } from "./ui";

interface ChangePasswordModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: (message: string) => void;
}

export const ChangePasswordModal: React.FC<ChangePasswordModalProps> = ({
  open,
  onClose,
  onSuccess,
}) => {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPasswords, setShowPasswords] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const resetAndClose = () => {
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setErrorMsg(null);
    setSuccessMsg(null);
    onClose();
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) {
        setCurrentPassword("");
        setNewPassword("");
        setConfirmPassword("");
        setErrorMsg(null);
        setSuccessMsg(null);
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, onClose]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setSuccessMsg(null);

    if (newPassword.length < 6) {
      setErrorMsg("New password must be at least 6 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorMsg("New password and confirmation do not match.");
      return;
    }
    if (newPassword === currentPassword) {
      setErrorMsg("New password must be different from your current password.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await changeAccountPassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setSuccessMsg(res.message);
      onSuccess?.(res.message);
    } catch (err) {
      setErrorMsg(parseProfileApiError(err).message);
    } finally {
      setSubmitting(false);
    }
  };

  const inputType = showPasswords ? "text" : "password";

  return (
    <ModalPortal>
      <div className="lg-modal-backdrop" role="presentation" onClick={resetAndClose}>
        <div
          className="lg-modal-card"
          role="dialog"
          aria-modal="true"
          aria-labelledby="change-password-title"
          style={{ maxWidth: 460 }}
          onClick={(e) => e.stopPropagation()}
        >
          <div className="lg-modal-header">
            <div>
              <h3
                id="change-password-title"
                style={{ margin: 0, display: "inline-flex", alignItems: "center", gap: 8 }}
              >
                <KeyRound size={18} aria-hidden="true" />
                Change Account Password
              </h3>
              <p className="text-muted text-sm" style={{ marginTop: "0.25rem" }}>
                Update your ScholarPal login password. Accounts signed in exclusively via Google or
                Apple can use Forgot Password to add a local password.
              </p>
            </div>
            <button
              type="button"
              className="lg-collapse-btn"
              onClick={resetAndClose}
              aria-label="Close password dialog"
            >
              <X size={16} />
            </button>
          </div>

          {errorMsg && (
            <div className="alert-banner danger-banner" role="alert">
              <AlertCircle size={15} />
              <span>{errorMsg}</span>
            </div>
          )}

          {successMsg && (
            <div className="alert-banner info-banner" role="status">
              <CheckCircle2 size={15} />
              <span>{successMsg}</span>
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}
          >
            <div>
              <label className="input-label" htmlFor="cp-current-password">
                Current Password
              </label>
              <input
                id="cp-current-password"
                type={inputType}
                required
                autoComplete="current-password"
                className="input-field"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
              />
            </div>

            <div>
              <label className="input-label" htmlFor="cp-new-password">
                New Password (min 6 characters)
              </label>
              <input
                id="cp-new-password"
                type={inputType}
                required
                minLength={6}
                autoComplete="new-password"
                className="input-field"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
              />
            </div>

            <div>
              <label className="input-label" htmlFor="cp-confirm-password">
                Confirm New Password
              </label>
              <input
                id="cp-confirm-password"
                type={inputType}
                required
                minLength={6}
                autoComplete="new-password"
                className="input-field"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </div>

            <label
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.45rem",
                fontSize: "0.8rem",
                color: "#5c574e",
                cursor: "pointer",
              }}
            >
              <input
                type="checkbox"
                checked={showPasswords}
                onChange={(e) => setShowPasswords(e.target.checked)}
              />
              {showPasswords ? <EyeOff size={14} /> : <Eye size={14} />}
              <span>Show passwords</span>
            </label>

            <div className="lg-modal-actions">
              <Button type="button" variant="outline" size="sm" onClick={resetAndClose}>
                {successMsg ? "Done" : "Cancel"}
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={submitting}>
                {submitting ? "Updating..." : "Update Password"}
              </Button>
            </div>
          </form>
        </div>
      </div>
    </ModalPortal>
  );
};
