import type { NavSection } from "../types/aegis";

export interface PageMetaEntry {
  title: string;
  subtitle: string;
}

export const PAGE_META: Record<NavSection, PageMetaEntry> = {
  landing: {
    title: "Mission Brief",
    subtitle: "Evidence-first investigation & human-gated remediation brief",
  },
  overview: {
    title: "Command Center",
    subtitle: "Live telemetry, topology & approval summary",
  },
  incidents: {
    title: "Incident Registry",
    subtitle: "All detected and triggered incidents",
  },
  infrastructure: {
    title: "Infrastructure Explorer",
    subtitle: "Dependency topology — 2D and 3D views",
  },
  investigation: {
    title: "Investigation Workspace",
    subtitle: "Evidence, root-cause hypotheses & remediation",
  },
  approvals: {
    title: "Human Approval Center",
    subtitle: "Server-enforced remediation gate",
  },
  timeline: {
    title: "Event Timeline",
    subtitle: "Live SSE stream — all gateway events",
  },
  history: {
    title: "Incident History",
    subtitle: "Memory episodes & execution ledger",
  },
  health: {
    title: "System Health",
    subtitle: "Dependencies, security & cost telemetry",
  },
  settings: {
    title: "Settings",
    subtitle: "Operator identity & telemetry configuration",
  },
};
