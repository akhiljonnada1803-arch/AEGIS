import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { InvestigationPanel } from "../components/InvestigationPanel";
import { HistoryScreen } from "../components/HistoryScreen";
import { useAegisStore } from "../store/useAegisStore";

describe("Phase 2.4.14 Frontend Approval Safety & Simulated Polish", () => {
  beforeEach(() => {
    useAegisStore.setState({
      selectedIncidentId: "IR-2414-UI",
      actionError: null,
      submittingApprovalId: null,
      approvals: [
        {
          approval_id: "APR-2414-UI",
          incident_id: "IR-2414-UI",
          proposal_id: "PROP-2414-UI",
          action: "revert_config",
          target: "registration-api",
          environment: "production",
          change_id: "CFG-204",
          risk: "medium",
          blast_radius: ["Brief connection reset"],
          status: "pending",
          execution_mode: "trueforge",
          created_at: "2026-12-06T16:00:00Z",
        },
      ],
      selectedIncidentDetail: {
        id: "IR-2414-UI",
        scenario: "db_conn_leak",
        source: "scenario",
        severity: "critical",
        status: "awaiting_approval",
        raw_status: "AWAITING_HUMAN_APPROVAL",
        phase: "human_approval",
        execution_mode: "simulated",
        metadata: {
          alert_name: "registration-api-error-rate-high",
          service: "registration-api",
          metric: "error_rate_pct",
          value: 21.3,
          threshold: 1.0,
          description: "Pool exhausted",
          triggered_at: "2026-11-20T09:02:00Z",
        },
        evidence: [],
        hypotheses: [],
        proposal: {
          proposal_id: "PROP-2414-UI",
          action: "revert_config",
          target: "registration-api",
          change_id: "CFG-204",
          risk: "medium",
          description: "Revert CFG-204",
          blast_radius: "Brief connection reset",
          rollback_plan: ["Re-apply CFG-204"],
          execution_mode: "simulated",
        },
        validation: { status: "passed", warnings: [], failed_checks: [] },
        approval: { approval_id: "APR-2414-UI", decision: "PENDING", approver: null, reason: null },
        execution: null,
        verification: null,
        historical_references: [],
        updated_at: "2026-12-06T16:00:00Z",
      },
    });
  });

  it("requires confirmation modal before calling submitApprovalDecision and supports cancellation", async () => {
    const spy = vi.fn().mockResolvedValue(true);
    useAegisStore.setState({ submitApprovalDecision: spy });

    render(<InvestigationPanel />);
    expect(screen.queryByText("Quick Approve")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Review & Approve" }));
    expect(spy).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText(/Incident ID: IR-2414-UI/)).toBeInTheDocument();
    expect(screen.getByText(/Target Service: registration-api/)).toBeInTheDocument();
    expect(screen.getByText(/Environment: production/)).toBeInTheDocument();
    expect(screen.getByText(/Proposed Change: CFG-204/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(spy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Review & Approve" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Approve" }));
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  });

  it("blocks duplicate clicks while submitting and keeps dialog open on API failure", async () => {
    const spy = vi.fn().mockImplementation(async () => {
      useAegisStore.setState({ actionError: "Approval expired (409)" });
      return false;
    });
    useAegisStore.setState({ submitApprovalDecision: spy });

    render(<InvestigationPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Review & Approve" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Approve" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Approval expired (409)"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    // Duplicate click blocked when submittingApprovalId is active
    useAegisStore.setState({ submittingApprovalId: "APR-2414-UI" });
    await waitFor(() => {
      const btns = screen.getAllByRole("button", { name: "Submitting..." });
      expect(btns.length).toBeGreaterThanOrEqual(1);
      btns.forEach((b) => expect(b).toBeDisabled());
    });
  });

  it("labels ledger entries in HistoryScreen as SIMULATED", () => {
    useAegisStore.setState({
      memoryEpisodes: [],
      ledgerRecords: [
        {
          action: "revert_config",
          target: "registration-api",
          status: "simulated_applied",
          incident_id: "IR-2414-UI",
          proposal_id: "PROP-2414-UI",
          change_id: "CFG-204",
          mode: "SIMULATION",
        },
      ],
    });
    render(<HistoryScreen />);
    expect(screen.getByText("SIMULATED (SIMULATION)")).toBeInTheDocument();
  });
});
