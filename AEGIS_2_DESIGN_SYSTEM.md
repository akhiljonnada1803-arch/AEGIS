# AEGIS 2.0 Design System

## 1. Brand Identity
- **Brand:** AEGIS 2.0
- **Direction:** Oxblood & Burgundy – Premium Enterprise
- **Interface Architecture:** Hybrid — Dark Burgundy Navigation (`#21131D`) + Light Enterprise Workspace (`#FCF9FA`)

## 2. Color Tokens

### Brand Tokens
| Token | Hex | Usage |
| :--- | :--- | :--- |
| `--aegis-brand-950` | `#21131D` | Dark Burgundy sidebar canvas |
| `--aegis-brand-900` | `#30101D` | Primary button border, shield gradient end |
| `--aegis-brand-800` | `#54152B` | Primary CTA fill, active sidebar pill, active 2D/3D toggle |
| `--aegis-brand-700` | `#76263D` | Hover CTA fill, active stage highlight |
| `--aegis-brand-500` | `#A44960` | Active nav border, secondary chart bars |
| `--aegis-brand-300` | `#D28A98` | Muted rose sidebar text, default topology edges |
| `--aegis-brand-100` | `#F5E9EC` | Selected incident/node tint, subtle brand badge |

### Workspace Tokens
| Token | Hex | Usage |
| :--- | :--- | :--- |
| `--aegis-bg-canvas` | `#FCF9FA` | Main workspace background & inner cards |
| `--aegis-bg-card` | `#FFFFFF` | Primary elevated cards & header |
| `--aegis-bg-subtle` | `#F7F1F3` | Metadata wells, stage stepper bar, inspector header |
| `--aegis-border` | `#EDE1E5` | Minimal card & divider borders |
| `--aegis-border-strong` | `#DFCCD3` | Interactive inputs & secondary buttons |

### Typography Tokens
| Token | Hex | Usage |
| :--- | :--- | :--- |
| `--aegis-ink-primary` | `#271820` | Headings, KPI figures, primary body text |
| `--aegis-ink-secondary` | `#74656B` | Card subtitles, metadata labels |
| `--aegis-ink-muted` | `#978A90` | Empty states, secondary timestamps |

### Semantic Tokens (Independent of Brand)
| Token | Hex | Usage |
| :--- | :--- | :--- |
| `--aegis-sem-critical` | `#B42332` | Critical incidents, escalated state, reject CTA |
| `--aegis-sem-high` | `#C65B32` | High/degraded active incidents |
| `--aegis-sem-medium` | `#A66C16` | Pending approvals, simulated execution warning |
| `--aegis-sem-healthy` | `#187A56` | Verified recovery, healthy nodes, approve CTA |
| `--aegis-sem-info` | `#3568A8` | Telemetry evidence, execution/verification stage |

## 3. Typography
- **Headings:** `Anybody` (600, 700, 800) with `-0.015em` tracking.
- **Body:** `Atkinson Hyperlegible Next` (400, 500, 600, 700).
- **Technical Labels & Data:** `Arimo` with `font-variant-numeric: tabular-nums`.

## 4. Layout & Responsiveness
- **Desktop Sidebar:** `248px` expanded, `76px` collapsed (`PanelLeftClose`/`PanelLeftOpen` toggle).
- **Breakpoints:**
  - `<= 1200px`: 5-card KPI grid collapses to 3 columns; 2-column & 3-column grids stack cleanly.
  - `<= 900px`: Sidebar stacks as top navigation bar with mobile menu toggle; KPI grid collapses to 2 columns.
