import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  AlertTriangle,
  Bell,
  CheckSquare,
  Clock,
  History,
  LayoutDashboard,
  Moon,
  MoreHorizontal,
  Network,
  Search,
  Shield,
  Sun,
  X,
  type LucideIcon,
} from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import type { NavSection } from "../types/aegis";
import { fmtTime } from "../utils/fmt";
import { AegisLogo, BACK, EXPO } from "./ui/corbel-primitives";

export const NAV_ITEMS: { id: NavSection; label: string; icon: LucideIcon }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "incidents", label: "Incidents", icon: AlertTriangle },
  { id: "infrastructure", label: "Topology", icon: Network },
  { id: "investigation", label: "Investigate", icon: Search },
  { id: "approvals", label: "Approvals", icon: CheckSquare },
  { id: "timeline", label: "Timeline", icon: Clock },
  { id: "history", label: "History", icon: History },
  { id: "health", label: "Health", icon: Activity },
  { id: "landing", label: "Mission Brief", icon: Shield },
];

const MORE_SHEET_GROUPS: { id: string; label: string; items: NavSection[] }[] = [
  { id: "ops", label: "Operations", items: ["incidents", "infrastructure", "investigation", "timeline"] },
  { id: "system", label: "System & Governance", items: ["history", "health", "landing"] },
];

export const Sidebar: React.FC = () => {
  const activeNav = useAegisStore((s) => s.activeNav);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);
  const theme = useAegisStore((s) => s.theme);
  const setTheme = useAegisStore((s) => s.setTheme);
  const events = useAegisStore((s) => s.events);
  const approvals = useAegisStore((s) => s.approvals);

  const pendingCount = approvals.filter((a) => a.status === "pending").length;
  const [bellOpen, setBellOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [readIds, setReadIds] = useState<Set<number>>(() => new Set());

  const moreBtnRef = useRef<HTMLButtonElement | null>(null);
  const sheetRef = useRef<HTMLDivElement | null>(null);

  const recentNotices = useMemo(() => events.slice(0, 6), [events]);
  const unreadCount = recentNotices.filter((e) => !readIds.has(e.id)).length + pendingCount;

  const toggleTheme = (btn: HTMLElement | null) => {
    const next = theme === "dark" ? "light" : "dark";
    const rootEl = document.querySelector<HTMLElement>(".cb");
    const flip = () => {
      if (rootEl) rootEl.dataset.theme = next;
      setTheme(next);
    };
    const doc = document as Document & {
      startViewTransition?: (cb: () => void) => { ready: Promise<void> };
    };
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (!doc.startViewTransition || reduced || !btn) {
      flip();
      return;
    }
    const r = btn.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    const end = Math.hypot(
      Math.max(x, window.innerWidth - x),
      Math.max(y, window.innerHeight - y),
    );
    doc
      .startViewTransition(flip)
      .ready.then(() => {
        document.documentElement.animate(
          { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${end}px at ${x}px ${y}px)`] },
          {
            duration: 550,
            easing: "cubic-bezier(.65,0,.35,1)",
            pseudoElement: "::view-transition-new(root)",
          },
        );
      })
      .catch(() => {});
  };

  useEffect(() => {
    if (!bellOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setBellOpen(false);
    };
    const onDown = (e: PointerEvent) => {
      if (!(e.target as HTMLElement | null)?.closest("[data-cb-bell]")) {
        setBellOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [bellOpen]);

  const closeMore = useCallback(() => {
    setMoreOpen(false);
    moreBtnRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!moreOpen) return;
    const target =
      sheetRef.current?.querySelector<HTMLElement>('[aria-current="page"]') ??
      sheetRef.current?.querySelector<HTMLElement>("button");
    target?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeMore();
        return;
      }
      if (e.key !== "Tab" || !sheetRef.current) return;
      const els = Array.from(sheetRef.current.querySelectorAll<HTMLElement>("button"));
      if (!els.length) return;
      const first = els[0];
      const last = els[els.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [moreOpen, closeMore]);

  const dockBtns: {
    id: string;
    label: string;
    icon: LucideIcon;
    onClick: (el: HTMLButtonElement) => void;
    current?: boolean;
    expanded?: boolean;
    bell?: boolean;
    className?: string;
  }[] = [
    {
      id: "health",
      label: "System Health",
      icon: Activity,
      onClick: () => setActiveNav("health"),
      current: activeNav === "health",
      className: "max-lg:hidden",
    },
    {
      id: "history",
      label: "Incident History",
      icon: History,
      onClick: () => setActiveNav("history"),
      current: activeNav === "history",
      className: "max-lg:hidden",
    },
    {
      id: "landing",
      label: "Mission Brief",
      icon: Shield,
      onClick: () => setActiveNav("landing"),
      current: activeNav === "landing",
      className: "max-lg:hidden",
    },
    {
      id: "more",
      label: "More pages",
      icon: MoreHorizontal,
      onClick: () => {
        setBellOpen(false);
        setMoreOpen((o) => !o);
      },
      expanded: moreOpen,
      className: "lg:hidden",
    },
    {
      id: "bell",
      label: "Alerts & Approvals",
      icon: Bell,
      onClick: () => setBellOpen((b) => !b),
      expanded: bellOpen,
      bell: true,
    },
    {
      id: "theme",
      label: theme === "dark" ? "Switch to light theme" : "Switch to dark theme",
      icon: theme === "dark" ? Sun : Moon,
      onClick: (el) => toggleTheme(el),
    },
  ];

  const inMoreSheet = !["overview", "approvals"].includes(activeNav);

  return (
    <>
      <div className="fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-40 flex justify-center lg:absolute lg:inset-x-auto lg:bottom-0 lg:left-5 lg:top-0 lg:items-center">
        <motion.nav
          aria-label="Primary dock"
          data-cb-bell=""
          className="relative flex gap-1 rounded-full bg-[var(--cb-dock)] p-1.5 text-[var(--cb-on-dock)] shadow-[0_20px_40px_-18px_rgba(10,20,30,.5)] lg:flex-col lg:p-2 [.cb[data-theme=dark]_&]:shadow-[inset_0_0_0_1px_var(--cb-line),0_20px_40px_-18px_rgba(0,0,0,.6)] [.cb[data-theme=dark]_&]:backdrop-blur-[18px]"
          initial={{ opacity: 0, scale: 0.94 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.45, ease: EXPO }}
        >
          <button
            type="button"
            onClick={() => setActiveNav("overview")}
            aria-current={activeNav === "overview" ? "page" : undefined}
            aria-label="Command Center"
            className="cb-dock-btn lg:hidden"
          >
            <AegisLogo className="h-[19px] w-[19px]" />
          </button>
          <button
            type="button"
            onClick={() => setActiveNav("approvals")}
            aria-current={activeNav === "approvals" ? "page" : undefined}
            aria-label={`Human Approval Center, ${pendingCount} pending`}
            className="cb-dock-btn lg:hidden"
          >
            <CheckSquare size={18} aria-hidden="true" />
            {pendingCount > 0 && (
              <span className="absolute right-px top-0.5 h-[18px] min-w-[18px] rounded-full bg-[var(--cb-coral)] px-[5px] text-center text-[11px] font-bold leading-[18px] text-[#14202a]">
                {pendingCount}
              </span>
            )}
          </button>
          <span className="mx-1 my-2.5 w-px bg-white/15 lg:hidden" aria-hidden="true" />

          {dockBtns.map((b) => (
            <div key={b.id} className="contents">
              {b.id === "bell" && (
                <span
                  className="mx-1 my-2.5 w-px bg-white/15 lg:mx-2.5 lg:my-1 lg:h-px lg:w-auto"
                  aria-hidden="true"
                />
              )}
              <button
                type="button"
                ref={b.id === "more" ? moreBtnRef : undefined}
                onClick={(e) => b.onClick(e.currentTarget)}
                aria-label={b.label}
                aria-current={b.current ? "page" : undefined}
                aria-expanded={b.bell || b.id === "more" ? b.expanded : undefined}
                aria-haspopup={b.bell || b.id === "more" ? "dialog" : undefined}
                data-on={b.id === "more" && inMoreSheet ? "true" : undefined}
                className={`cb-dock-btn ${b.className ?? ""}`}
              >
                <b.icon size={18} aria-hidden="true" />
                {b.bell && unreadCount > 0 && (
                  <span
                    className="absolute right-[10px] top-[10px] h-2 w-2 rounded-full bg-[var(--cb-down)] shadow-[0_0_0_2px_var(--cb-dock)]"
                    aria-hidden="true"
                  />
                )}
                <span className="cb-tipr">{b.id === "theme" ? "Theme" : b.label}</span>
              </button>
            </div>
          ))}

          <AnimatePresence>
            {bellOpen && (
              <div className="absolute bottom-[calc(100%+10px)] left-1/2 w-[min(360px,calc(100vw-24px))] -translate-x-1/2 lg:bottom-auto lg:left-[calc(100%+14px)] lg:top-1/2 lg:translate-x-0 lg:-translate-y-1/2">
                <motion.div
                  role="dialog"
                  aria-label="Notifications"
                  className="cb-float overflow-hidden rounded-[22px] text-[var(--cb-text)]"
                  initial={{ opacity: 0, scale: 0.95, y: 8 }}
                  animate={{ opacity: 1, scale: 1, y: 0 }}
                  exit={{ opacity: 0, scale: 0.97, y: 4, transition: { duration: 0.15 } }}
                  transition={{ duration: 0.25, ease: BACK }}
                >
                  <div className="flex items-center justify-between border-b border-[var(--cb-line)] px-4 py-3.5">
                    <b className="text-sm font-bold">
                      Alerts &amp; Queue ({pendingCount} pending)
                    </b>
                    <button
                      type="button"
                      className="border-0 bg-transparent text-[12.5px] font-semibold text-[var(--cb-primary-ink)] hover:underline"
                      onClick={() => setReadIds(new Set(recentNotices.map((e) => e.id)))}
                    >
                      Mark read
                    </button>
                  </div>
                  <ul className="m-0 max-h-[300px] list-none overflow-y-auto p-0">
                    {pendingCount > 0 && (
                      <li className="border-b border-[var(--cb-line)] bg-[var(--cb-warn-soft)] px-4 py-3">
                        <button
                          type="button"
                          onClick={() => {
                            setActiveNav("approvals");
                            setBellOpen(false);
                          }}
                          className="flex w-full items-center justify-between border-0 bg-transparent p-0 text-left text-[13px] font-semibold text-[var(--cb-warn)]"
                        >
                          <span>{pendingCount} remediation approval(s) awaiting decision</span>
                          <span className="underline">Review</span>
                        </button>
                      </li>
                    )}
                    {recentNotices.length === 0 ? (
                      <li className="cb-faint px-4 py-6 text-center text-xs">
                        No live SSE events captured yet.
                      </li>
                    ) : (
                      recentNotices.map((ev) => {
                        const unread = !readIds.has(ev.id);
                        return (
                          <li
                            key={ev.id}
                            className={`flex gap-2.5 border-b border-[var(--cb-line)] px-4 py-2.5 last:border-b-0 ${
                              unread ? "bg-[color-mix(in_srgb,var(--cb-primary-soft)_45%,transparent)]" : ""
                            }`}
                          >
                            <span className="cb-well grid h-7 w-7 flex-none place-items-center rounded-full text-[var(--cb-primary)]">
                              <Clock size={14} aria-hidden="true" />
                            </span>
                            <span className="min-w-0">
                              <p className="m-0 truncate text-[12.5px] font-semibold">
                                {ev.event} {ev.incident_id ? `• ${ev.incident_id}` : ""}
                              </p>
                              <small className="cb-faint text-[11px]">{fmtTime(ev.timestamp)}</small>
                            </span>
                          </li>
                        );
                      })
                    )}
                  </ul>
                </motion.div>
              </div>
            )}
          </AnimatePresence>
        </motion.nav>
      </div>

      {/* Mobile More Navigation Sheet */}
      <AnimatePresence>
        {moreOpen && (
          <>
            <motion.button
              type="button"
              tabIndex={-1}
              aria-label="Close navigation menu"
              onClick={closeMore}
              className="fixed inset-0 z-[44] cursor-default border-0 bg-[rgba(10,16,20,.32)] backdrop-blur-[2px] lg:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
            />
            <motion.div
              ref={sheetRef}
              role="dialog"
              aria-modal="true"
              aria-label="Navigation pages"
              className="cb-float cb-scroll fixed inset-x-3 bottom-[calc(max(12px,env(safe-area-inset-bottom))+68px)] z-[45] mx-auto max-h-[calc(100dvh-110px)] max-w-[380px] overflow-y-auto rounded-[24px] p-2 text-[var(--cb-text)] lg:hidden"
              initial={{ opacity: 0, y: 16, scale: 0.97 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 10, scale: 0.98, transition: { duration: 0.16 } }}
              transition={{ duration: 0.3, ease: BACK }}
            >
              <div className="flex items-center justify-between px-2.5 pb-1 pt-1">
                <p className="m-0 text-[15px] font-bold">Command Center Pages</p>
                <button
                  type="button"
                  onClick={closeMore}
                  aria-label="Close"
                  className="cb-muted grid h-11 w-11 place-items-center rounded-full border-0 bg-transparent hover:bg-[var(--cb-well)]"
                >
                  <X size={18} aria-hidden="true" />
                </button>
              </div>
              {MORE_SHEET_GROUPS.map((grp) => (
                <nav key={grp.id} aria-label={grp.label} className="mt-1">
                  <p className="cb-faint m-0 px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-[0.06em]">
                    {grp.label}
                  </p>
                  <ul className="m-0 grid list-none gap-0.5 p-0">
                    {grp.items.map((id) => {
                      const item = NAV_ITEMS.find((n) => n.id === id);
                      if (!item) return null;
                      const Icon = item.icon;
                      const on = activeNav === id;
                      return (
                        <li key={id}>
                          <button
                            type="button"
                            aria-current={on ? "page" : undefined}
                            onClick={() => {
                              setActiveNav(id);
                              closeMore();
                            }}
                            className={`flex h-11 w-full items-center gap-3 rounded-[14px] border-0 px-3 text-left text-[14px] font-semibold transition-colors ${
                              on
                                ? "bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                                : "bg-transparent text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
                            }`}
                          >
                            <Icon size={18} aria-hidden="true" className={on ? "" : "cb-muted"} />
                            {item.label}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </nav>
              ))}
            </motion.div>
          </>
        )}
      </AnimatePresence>
    </>
  );
};
