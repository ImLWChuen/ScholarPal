import React from "react";
import { createPortal } from "react-dom";

interface ModalPortalProps {
  children: React.ReactNode;
}

/**
 * Renders modal backdrops directly under document.body so `position: fixed`
 * escapes ancestor `backdrop-filter` containing blocks (e.g. `.lg-workspace-canvas`).
 */
export const ModalPortal: React.FC<ModalPortalProps> = ({ children }) => {
  if (typeof document === "undefined" || !document.body) {
    return <>{children}</>;
  }
  return createPortal(children, document.body);
};
