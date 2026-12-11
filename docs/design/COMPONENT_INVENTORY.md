# AEGIS 2.0 Component Inventory & Screen Mapping

## 1. Core Application Shell
| Component | File | Role | Store / API Dependencies |
| :--- | :--- | :--- | :--- |
| `App` | `frontend/src/App.tsx` | Root shell, top header, view router, History/Health/Settings views | `useAegisStore` (`/api/health`, `/api/topology`, `/api/incidents`, `/api/approvals`, `/api/memory`, `/api/ledger`, `/api/cost/summary`, `/api/security/status`, `/api/events`) |
| `Sidebar` | `frontend/src/components/Sidebar.tsx` | Dark burgundy (`#21131D`) collapsible sidebar (248px/76px), mobile toggle, SSE & execution mode status | `activeNav`, `connection`, `health`, `approvals` |

## 2. Screen-by-Screen Component Mapping
| # | Screen | Primary Components | Key Features |
| :--- | :--- | :--- | :--- |
| 1 | Landing Page (`landing`) | `LandingPage.tsx` (plus static `web/index.html` at `/`) | Oxblood hero, live gateway KPIs, 5-stage pipeline, live scenario cards |
| 2 | Overview / Command Center (`overview`) | `KpiStrip.tsx`, `OverviewAnalytics.tsx`, `Topology2D.tsx`/`3D`, `IncidentPanel.tsx`, `InvestigationPanel.tsx`, `ApprovalQueue.tsx`, `EventStream.tsx` | Large KPI cards, Severity Distribution, Event Trend chart, Health Summary |
| 3 | Incident Registry (`incidents`) | `IncidentPanel.tsx`, `InvestigationPanel.tsx` | Search by ID/service, severity filter, keyboard-accessible rows, scenario trigger |
| 4 | Infrastructure Dependency Explorer (`infrastructure`) | `Topology2D.tsx`, `Topology3D.tsx`, `App.tsx` | Node search, health filter, 2D/3D segmented toggle, Node Inspector drawer, WebGL 2D fallback |
| 5 | Investigation Workspace (`investigation`) | `IncidentPanel.tsx`, `InvestigationPanel.tsx` | Confirmed telemetry evidence vs unconfirmed hypotheses, confidence bars, proposal/verification |
| 6 | Human Approval Center (`approvals`) | `ApprovalQueue.tsx`, `InvestigationPanel.tsx` | Action/target/risk/blast radius, evidence summary, rationale input, server-enforced Approve/Reject |
| 7 | Event Timeline (`timeline`) | `EventStream.tsx` | Search, event type filter, monotonic SSE IDs, `Last ID` indicator |
| 8 | Incident History (`history`) | `App.tsx` (`history` case) | Incident Memory Episodes + Remediation Execution Ledger |
| 9 | System Health (`health`) | `App.tsx` (`health` case) | Dependency health grid, Security & Encryption Status, Cost Intelligence |
| 10 | Settings (`settings`) | `App.tsx` (`settings` case) | Operator Identity (`X-Operator-Id`), Telemetry Stale Threshold |
