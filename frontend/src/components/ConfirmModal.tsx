import React, { useEffect, useRef } from "react";

const FOCUSABLE_SELECTOR = [
  "button:not([disabled])",
  "[href]",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"]):not([disabled])',
].join(", ");

export function getFocusableElements(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
}

interface ConfirmModalProps {
  open: boolean;
  busy?: boolean;
  onClose: () => void;
  titleId: string;
  descId?: string;
  title: React.ReactNode;
  badgeText?: string;
  tone?: "approve" | "reject" | "neutral";
  backdropTestId?: string;
  backgroundRef?: React.RefObject<HTMLDivElement | null>;
  children: React.ReactNode;
}

/**
 * Accessible modal dialog with initial focus placement, Tab/Shift+Tab wrapping,
 * background inertness, Escape handling, and focus restoration on close.
 */
export const ConfirmModal: React.FC<ConfirmModalProps> = ({
  open,
  busy = false,
  onClose,
  titleId,
  descId,
  title,
  badgeText,
  tone = "neutral",
  backdropTestId = "aegis-modal-backdrop",
  backgroundRef,
  children,
}) => {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  // Mark external background subtree inert & aria-hidden while modal is open
  useEffect(() => {
    const bg = backgroundRef?.current;
    if (!bg) return;
    if (open) {
      bg.setAttribute("inert", "");
      bg.setAttribute("aria-hidden", "true");
    } else {
      bg.removeAttribute("inert");
      bg.removeAttribute("aria-hidden");
    }
    return () => {
      bg.removeAttribute("inert");
      bg.removeAttribute("aria-hidden");
    };
  }, [open, backgroundRef]);

  // Move focus inside modal on open and restore to trigger element on close
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      wasOpenRef.current = true;
      triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const focusables = getFocusableElements(dialogRef.current);
      if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialogRef.current?.focus();
      }
    } else if (!open && wasOpenRef.current) {
      wasOpenRef.current = false;
      const trigger = triggerRef.current;
      triggerRef.current = null;
      if (trigger && trigger.isConnected) {
        trigger.focus();
      }
    }
  }, [open]);

  // Trap Tab / Shift+Tab, handle Escape, and redirect stray focus back into modal
  useEffect(() => {
    if (!open) return;

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (!busy) {
          e.preventDefault();
          onClose();
        }
        return;
      }

      if (e.key === "Tab") {
        const focusables = getFocusableElements(dialogRef.current);
        if (focusables.length === 0) {
          e.preventDefault();
          dialogRef.current?.focus();
          return;
        }

        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        const inside = Boolean(active && dialogRef.current?.contains(active));

        if (!inside) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
          return;
        }

        if (e.shiftKey && active === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && active === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    const onFocusIn = (e: FocusEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target || !dialogRef.current || dialogRef.current.contains(target)) {
        return;
      }
      const focusables = getFocusableElements(dialogRef.current);
      if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialogRef.current.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("focusin", onFocusIn);
    };
  }, [open, busy, onClose]);

  if (!open) return null;

  const headerBg =
    tone === "approve"
      ? "var(--aegis-sem-healthy-bg)"
      : tone === "reject"
      ? "var(--aegis-sem-critical-bg)"
      : "var(--cb-surface-2)";
  const headerBorder =
    tone === "approve"
      ? "var(--aegis-sem-healthy-border)"
      : tone === "reject"
      ? "var(--aegis-sem-critical-border)"
      : "var(--cb-line)";
  const titleColor =
    tone === "approve"
      ? "var(--aegis-sem-healthy)"
      : tone === "reject"
      ? "var(--aegis-sem-critical)"
      : "var(--cb-text)";

  return (
    <div
      className="aegis-modal-backdrop"
      data-testid={backdropTestId}
      onClick={() => {
        if (!busy) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        tabIndex={-1}
        className="aegis-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="panel-header"
          style={{
            backgroundColor: headerBg,
            borderBottom: `1px solid ${headerBorder}`,
          }}
        >
          <span id={titleId} className="panel-title" style={{ color: titleColor }}>
            {title}
          </span>
          {badgeText && <span className="status-badge">{badgeText}</span>}
        </div>
        <div style={{ padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
          {children}
        </div>
      </div>
    </div>
  );
};
