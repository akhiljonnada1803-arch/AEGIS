import { describe, it, expect, beforeEach } from "vitest";
import { render } from "@testing-library/react";
import { IncidentPanel } from "../components/IncidentPanel";
import { InvestigationPanel } from "../components/InvestigationPanel";
import { ApprovalQueue } from "../components/ApprovalQueue";
import { EventStream } from "../components/EventStream";
import { HistoryScreen } from "../components/HistoryScreen";
import { useAegisStore } from "../store/useAegisStore";

describe("Frontend XSS rendering safety (AEGIS-AUD-001)", () => {
  const scriptPayload = "<script>alert('xss')</script>";
  const imgPayload = "<img src=x onerror=alert(1)>";
  const attrPayload = '" onmouseover="alert(2)';
  const jsUrlPayload = "javascript:alert(3)";

  const assertNoDomInjection = (container: HTMLElement, expectedTexts: string[]) => {
    expect(container.querySelectorAll("script").length).toBe(0);
    expect(container.querySelectorAll("img").length).toBe(0);
    expect(container.querySelectorAll("[onmouseover]").length).toBe(0);
    expect(container.querySelectorAll("a[href^='javascript:'], [src^='javascript:']").length).toBe(0);

    const text = container.textContent ?? "";
    for (const expected of expectedTexts) {
      expect(text).toContain(expected);
    }
  };

  beforeEach(() => {
    useAegisStore.setState({
      incidents: [
        {
          id: "INC-XSS-001",
          scenario: `bad_deploy ${scriptPayload}`,
          source: "gateway",
          severity: "critical",
          status: "awaiting_approval",
          phase: "approval",
          affected_services: [`checkout-api ${scriptPayload} ${imgPayload} ${attrPayload} ${jsUrlPayload}`],
          created_at: "2026-12-05T12:00:00Z",
          updated_at: "2026-12-05T12:00:10Z",
        },
      ],
      selectedIncidentId: "INC-XSS-001",
      selectedIncidentDetail: {
        id: "INC-XSS-001",
        scenario: `bad_deploy ${scriptPayload}`,
        source: "gateway",
        severity: "critical",
        status: "awaiting_approval",
        phase: "approval",
        execution_mode: "simulated",
        metadata: {
          service: `checkout-api ${attrPayload}`,
          alert_name: `5xx_spike ${imgPayload}`,
          metric: "5xx_rate_pct",
          value: 16.0,
          threshold: 1.0,
          description: `Alert ${scriptPayload} ${attrPayload}`,
          triggered_at: "2026-12-05T12:00:00Z",
        },
        evidence: [
          {
            source: "logs",
            timestamp: "2026-12-05T12:00:05Z",
            provenance: "observed",
            corroborating: true,
            description: `Evidence ${imgPayload}`,
          },
        ],
        hypotheses: [
          {
            id: "H1",
            label: `Hypothesis ${scriptPayload} ${imgPayload}`,
            confidence: 0.9,
            summary: `Summary ${attrPayload}`,
            supporting_evidence: [],
            contradicting_evidence: [],
            eliminated: false,
            elimination_reason: null,
            recommended_action: "rollback_deploy",
            provenance: "unconfirmed",
          },
        ],
        proposal: {
          proposal_id: "PROP-XSS-1",
          action: "rollback_deploy",
          target: `checkout-api ${jsUrlPayload}`,
          change_id: "DEPLOY-087",
          risk: "low",
          description: `Proposal ${scriptPayload}`,
          blast_radius: `checkout-api ${attrPayload}`,
          rollback_plan: [`Rollback ${imgPayload}`],
          execution_mode: "simulated",
        },
        validation: {
          status: "passed",
          warnings: [],
          failed_checks: [],
        },
        approval: {
          approval_id: "APR-XSS-1",
          decision: "pending",
          approver: null,
          reason: `Reason ${attrPayload}`,
        },
        execution: null,
        verification: {
          verdict: "recovered",
          metric_checked: "5xx_rate_pct",
          post_fix_value: 0.2,
          threshold: 1.0,
          details: `Verified ${imgPayload} ${jsUrlPayload}`,
          timestamp: "2026-12-05T12:01:00Z",
        },
        historical_references: [],
        report_text: `Report ${scriptPayload} ${attrPayload} ${jsUrlPayload}`,
        updated_at: "2026-12-05T12:01:00Z",
      },
      approvals: [
        {
          approval_id: "APR-XSS-1",
          incident_id: "INC-XSS-001",
          proposal_id: "PROP-XSS-1",
          action: `rollback_deploy ${scriptPayload}`,
          target: `checkout-api ${jsUrlPayload}`,
          change_id: "DEPLOY-087",
          risk: "low",
          blast_radius: [`blast ${imgPayload}`, `attr ${attrPayload}`],
          status: "pending",
          execution_mode: "simulated",
          created_at: "2026-12-05T12:00:30Z",
          evidence_summary: [`Evidence ${scriptPayload}`],
        },
      ],
      events: [
        {
          id: 1,
          event: `log_line ${scriptPayload} ${attrPayload}`,
          timestamp: "2026-12-05T12:00:05Z",
          incident_id: "INC-XSS-001",
          severity: "critical",
          source: "evidence_mcp",
          data: { message: `Log ${imgPayload} ${jsUrlPayload}` },
        },
      ],
      incidentTimeline: [
        {
          seq: 1,
          event_id: "evt-xss-1",
          event_type: "incident_triggered",
          timestamp: "2026-12-05T12:00:00Z",
          incident_id: "INC-XSS-001",
          details: { summary: `Timeline ${scriptPayload} ${imgPayload}` },
        },
      ],
      memoryEpisodes: [
        {
          incident_id: "INC-MEM-XSS",
          service: `registration-api ${attrPayload}`,
          top_cause: `Cause ${scriptPayload} ${imgPayload}`,
          fix_applied: `revert_config ${jsUrlPayload}`,
          outcome: "recovered",
          timestamp: "2026-12-05T11:00:00Z",
        },
      ],
      ledgerRecords: [
        {
          incident_id: "INC-XSS-001",
          action: `rollback_deploy ${scriptPayload}`,
          target: `checkout-api ${attrPayload}`,
          change_id: "DEPLOY-087",
          mode: "SIMULATION",
          status: "applied",
          timestamp: "2026-12-05T12:00:45Z",
        } as any,
      ],
    });
  });

  it("renders payloads safely in IncidentPanel", () => {
    const { container } = render(<IncidentPanel />);
    assertNoDomInjection(container, [scriptPayload, imgPayload, attrPayload, jsUrlPayload]);
  });

  it("renders payloads safely in InvestigationPanel (metadata, evidence, hypotheses, verification)", () => {
    const { container } = render(<InvestigationPanel />);
    assertNoDomInjection(container, [scriptPayload, imgPayload, attrPayload, jsUrlPayload]);
  });

  it("renders payloads safely in ApprovalQueue", () => {
    const { container } = render(<ApprovalQueue />);
    assertNoDomInjection(container, [scriptPayload, imgPayload, attrPayload, jsUrlPayload]);
  });

  it("renders payloads safely in EventStream (logs & timeline)", () => {
    const { container } = render(<EventStream />);
    assertNoDomInjection(container, [scriptPayload, imgPayload, attrPayload, jsUrlPayload]);
  });

  it("renders payloads safely in HistoryScreen (memory & applied fixes)", () => {
    const { container } = render(<HistoryScreen />);
    assertNoDomInjection(container, [scriptPayload, imgPayload, attrPayload, jsUrlPayload]);
  });
});
