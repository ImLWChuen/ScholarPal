import { useEffect, useState } from "react";

function remainingSeconds(expiresAt: string, serverNow: string, clientNow: number): number {
  const expiry = Date.parse(expiresAt);
  const server = Date.parse(serverNow);
  if (!Number.isFinite(expiry) || !Number.isFinite(server)) return 0;
  const serverOffset = server - clientNow;
  return Math.max(0, Math.ceil((expiry - (clientNow + serverOffset)) / 1000));
}

/** Countdown corrected for client/server clock skew and recalculated on tab visibility changes. */
export function useProposalCountdown(expiresAt: string, serverNow: string): number {
  const [remaining, setRemaining] = useState(() =>
    remainingSeconds(expiresAt, serverNow, Date.now()),
  );

  useEffect(() => {
    const serverOffset = Date.parse(serverNow) - Date.now();
    const update = () => {
      const expiry = Date.parse(expiresAt);
      if (!Number.isFinite(expiry) || !Number.isFinite(serverOffset)) {
        setRemaining(0);
        return;
      }
      setRemaining(Math.max(0, Math.ceil((expiry - (Date.now() + serverOffset)) / 1000)));
    };
    update();
    const timer = window.setInterval(update, 1000);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", update);
    };
  }, [expiresAt, serverNow]);

  return remaining;
}
