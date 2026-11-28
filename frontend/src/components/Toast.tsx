/** #14 — Global toast notification system */
import React, { useCallback, useEffect, useRef, useState } from "react";

export type ToastKind = "success" | "error" | "info";

export interface ToastMessage {
  id: string;
  kind: ToastKind;
  text: string;
}

// Singleton event bus so any component can fire a toast without prop drilling
type ToastListener = (t: ToastMessage) => void;
let _listener: ToastListener | null = null;

export function fireToast(kind: ToastKind, text: string) {
  const msg: ToastMessage = { id: `${Date.now()}-${Math.random()}`, kind, text };
  _listener?.(msg);
}

export const ToastContainer: React.FC = () => {
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const timers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
    const t = timers.current.get(id);
    if (t) clearTimeout(t);
    timers.current.delete(id);
  }, []);

  useEffect(() => {
    _listener = (msg) => {
      setToasts((prev) => [...prev.slice(-4), msg]); // keep max 5
      const timer = setTimeout(() => dismiss(msg.id), 4000);
      timers.current.set(msg.id, timer);
    };
    return () => { _listener = null; };
  }, [dismiss]);

  if (toasts.length === 0) return null;

  return (
    <div className="aegis-toast-container" aria-live="polite" aria-atomic="false">
      {toasts.map((t) => (
        <div key={t.id} className={`aegis-toast aegis-toast--${t.kind}`} role="status">
          <span style={{ flex: 1 }}>{t.text}</span>
          <button
            type="button"
            onClick={() => dismiss(t.id)}
            aria-label="Dismiss notification"
            style={{
              background: "transparent",
              border: "none",
              cursor: "pointer",
              color: "inherit",
              padding: "0 2px",
              fontSize: 16,
              lineHeight: 1,
              opacity: 0.7,
            }}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
};
