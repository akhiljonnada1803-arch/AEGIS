import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { ApprovalQueue } from '../components/ApprovalQueue';
import { Topology3D } from '../components/Topology3D';
import { HostedModeNotice } from '../components/HostedModeNotice';
import { useAegisStore } from '../store/useAegisStore';

describe('AEGIS Dashboard v2', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAegisStore.setState({
      authStatus: "authenticated",
      operator: { username: "operator-ui", role: "admin" },
      checkAuth: async () => {},
      connection: {
        status: 'disconnected',
        lastEventId: null,
        lastEventAt: null,
        lastSnapshotAt: null,
        staleThresholdMs: 20000,
      },
      backendReachable: true,
      health: {
        gateway: 'ok',
        execution_mode: 'simulated',
        timestamp: new Date().toISOString(),
        dependencies: {
          gateway: 'healthy',
        },
      },
      topology: {
        nodes: [
          {
            id: 'api-gateway',
            name: 'api-gateway',
            type: 'proxy',
            layer: 'edge',
            status: 'healthy',
            source: 'gateway',
            updated_at: new Date().toISOString(),
            metadata: {},
          },
        ],
        edges: [],
        updated_at: new Date().toISOString(),
      },
      incidents: [],
      selectedIncidentId: null,
      selectedIncidentDetail: null,
      approvals: [],
      events: [],
      memoryEpisodes: [],
      ledgerRecords: [],
      selectedNodeId: null,
      activeNav: 'overview',
      topologyView: '2d',
    });
  });

  it('displays BACKEND UNREACHABLE banner when backendReachable is false', () => {
    vi.spyOn(useAegisStore.getState(), 'fetchSnapshot').mockResolvedValue();
    vi.spyOn(useAegisStore.getState(), 'connectSSE').mockImplementation(() => {});
    useAegisStore.setState({ backendReachable: false, health: null });

    render(<App />);
    expect(
      screen.getAllByText('BACKEND UNREACHABLE — NO DATA AVAILABLE').length,
    ).toBeGreaterThan(0);
  });

  it('shows SIMULATED EXECUTION badge only when backend execution_mode is simulated', () => {
    vi.spyOn(useAegisStore.getState(), 'fetchSnapshot').mockResolvedValue();
    vi.spyOn(useAegisStore.getState(), 'connectSSE').mockImplementation(() => {});

    const { rerender } = render(<App />);
    expect(screen.getAllByText('SIMULATED EXECUTION').length).toBeGreaterThan(0);

    act(() => {
      useAegisStore.setState({
        health: {
          gateway: 'ok',
          execution_mode: 'production',
          timestamp: new Date().toISOString(),
          dependencies: {},
        },
      });
    });
    rerender(<App />);
    expect(screen.queryByText('SIMULATED EXECUTION')).not.toBeInTheDocument();
  });

  it('falls back to Topology2D when WebGL is unavailable in Topology3D', () => {
    const getContextSpy = vi
      .spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue(null);

    render(<Topology3D />);
    expect(
      screen.getByText(/WebGL unavailable in this browser\/GPU environment/i),
    ).toBeInTheDocument();
    getContextSpy.mockRestore();
  });

  it('marks stale telemetry when lastEventAt exceeds staleThresholdMs', () => {
    const store = useAegisStore.getState();

    useAegisStore.setState({
      connection: {
        status: 'live',
        lastEventId: 1,
        lastEventAt: new Date(Date.now() - 30000).toISOString(),
        lastSnapshotAt: new Date().toISOString(),
        staleThresholdMs: 20000,
      },
    });
    store.checkStaleness();
    expect(useAegisStore.getState().connection.status).toBe('stale');

    useAegisStore.setState({
      events: [
        {
          id: 1,
          timestamp: new Date().toISOString(),
          event: 'incident.detected',
          incident_id: 'INC-1',
          severity: 'high',
          source: 'gateway',
          data: {},
        },
      ],
    });
    expect(useAegisStore.getState().events).toHaveLength(1);
  });

  it('renders conflict error message when approval decision fails with 409', async () => {
    useAegisStore.setState({
      approvals: [
        {
          approval_id: 'APR-1',
          incident_id: 'INC-1',
          proposal_id: 'PROP-1',
          action: 'rollback_deploy',
          target: 'checkout-service',
          change_id: 'CHG-1',
          risk: 'high',
          blast_radius: ['checkout-service'],
          status: 'pending',
          execution_mode: 'simulated',
          created_at: new Date().toISOString(),
        },
      ],
    });

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Approval already resolved' }), {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    render(<ApprovalQueue />);
    const approveBtn = screen.getByRole('button', { name: /^approve$/i });
    await act(async () => {
      approveBtn.click();
    });
    const dialog = screen.getByRole('dialog');
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveTextContent('INC-1');
    expect(dialog).toHaveTextContent('rollback_deploy');
    expect(dialog).toHaveTextContent('checkout-service');
    expect(dialog).toHaveTextContent('HIGH');

    const confirmBtn = screen.getByRole('button', { name: /confirm approval/i });
    await act(async () => {
      confirmBtn.click();
    });

    expect(await screen.findByText(/Approval already resolved/i)).toBeInTheDocument();
  });

  it('opens distinct rejection dialog and cancels without calling fetch', async () => {
    useAegisStore.setState({
      approvals: [
        {
          approval_id: 'APR-2',
          incident_id: 'INC-2',
          proposal_id: 'PROP-2',
          action: 'restart_service',
          target: 'apache-service',
          change_id: 'CHG-2',
          risk: 'medium',
          blast_radius: ['apache-service', 'api-gateway'],
          status: 'pending',
          execution_mode: 'simulated',
          created_at: new Date().toISOString(),
        },
      ],
    });
    const fetchSpy = vi.spyOn(globalThis, 'fetch');

    render(<ApprovalQueue />);
    await act(async () => {
      screen.getByRole('button', { name: /^reject$/i }).click();
    });

    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent(/Confirm Remediation Rejection/i);
    expect(dialog).toHaveTextContent('INC-2');
    expect(dialog).toHaveTextContent('restart_service');
    expect(dialog).toHaveTextContent('apache-service');

    await act(async () => {
      screen.getByRole('button', { name: /^cancel$/i }).click();
    });

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('updates page header dynamically from PAGE_META when activeNav changes', () => {
    vi.spyOn(useAegisStore.getState(), 'fetchSnapshot').mockResolvedValue();
    vi.spyOn(useAegisStore.getState(), 'connectSSE').mockImplementation(() => {});
    useAegisStore.setState({ activeNav: 'overview' });

    const { rerender } = render(<App />);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Command Center');

    act(() => {
      useAegisStore.setState({ activeNav: 'approvals' });
    });
    rerender(<App />);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Human Approval Center');

    act(() => {
      useAegisStore.setState({ activeNav: 'history' });
    });
    rerender(<App />);
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Incident History');
  });

  it('enforces modal focus placement, Tab/Shift+Tab cycling, inert background, Escape, and focus restoration', async () => {
    useAegisStore.setState({
      approvals: [
        {
          approval_id: 'APR-A11Y',
          incident_id: 'INC-A11Y',
          proposal_id: 'PROP-A11Y',
          action: 'restart_service',
          target: 'apache-service',
          change_id: 'CHG-A11Y',
          risk: 'high',
          blast_radius: ['apache-service'],
          status: 'pending',
          execution_mode: 'simulated',
          created_at: new Date().toISOString(),
        },
      ],
    });

    render(<ApprovalQueue />);
    const approveBtn = screen.getByRole('button', { name: /^approve$/i });
    const rationaleInput = screen.getByLabelText(/Operator rationale for APR-A11Y/i);
    approveBtn.focus();
    expect(document.activeElement).toBe(approveBtn);

    await act(async () => {
      approveBtn.click();
    });

    const dialog = screen.getByRole('dialog');
    const cancelBtn = screen.getByRole('button', { name: /^cancel$/i });
    const confirmBtn = screen.getByRole('button', { name: /confirm approval/i });

    // 1. Initial focus placement inside modal
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(cancelBtn);

    // 2. Background content marked inert & aria-hidden
    const bgContainer = rationaleInput.closest('[inert]');
    expect(bgContainer).not.toBeNull();
    expect(bgContainer).toHaveAttribute('aria-hidden', 'true');

    // 3. Background interaction prevention (stray focus redirected back into modal)
    await act(async () => {
      rationaleInput.focus();
    });
    expect(dialog.contains(document.activeElement)).toBe(true);

    // 4. Tab cycling forward from last element -> first element
    confirmBtn.focus();
    expect(document.activeElement).toBe(confirmBtn);
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    });
    expect(document.activeElement).toBe(cancelBtn);

    // 5. Shift+Tab cycling backward from first element -> last element
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
    });
    expect(document.activeElement).toBe(confirmBtn);

    // 6. Escape dismissal restores focus to original trigger button
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(approveBtn);
  });

  it('prevents Escape and backdrop dismissal while an approval submission is in progress', async () => {
    useAegisStore.setState({
      approvals: [
        {
          approval_id: 'APR-BUSY',
          incident_id: 'INC-BUSY',
          proposal_id: 'PROP-BUSY',
          action: 'rollback_deploy',
          target: 'checkout-service',
          change_id: 'CHG-BUSY',
          risk: 'high',
          blast_radius: ['checkout-service'],
          status: 'pending',
          execution_mode: 'simulated',
          created_at: new Date().toISOString(),
        },
      ],
    });

    let resolveFetch!: (value: Response) => void;
    vi.spyOn(globalThis, 'fetch')
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      )
      .mockResolvedValue(
        new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } }),
      );

    render(<ApprovalQueue />);
    await act(async () => {
      screen.getByRole('button', { name: /^approve$/i }).click();
    });

    const confirmBtn = screen.getByRole('button', { name: /confirm approval/i });
    await act(async () => {
      confirmBtn.click();
    });

    // While request is in flight, both buttons are disabled and Escape/backdrop cannot dismiss
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^cancel$/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /submitting/i })).toBeDisabled();

    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      screen.getByTestId('approval-modal-backdrop').click();
    });
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    // Resolve fetch cleanly
    await act(async () => {
      resolveFetch(
        new Response(
          JSON.stringify({
            approval: {
              approval_id: 'APR-BUSY',
              incident_id: 'INC-BUSY',
              proposal_id: 'PROP-BUSY',
              action: 'rollback_deploy',
              target: 'checkout-service',
              change_id: 'CHG-BUSY',
              risk: 'high',
              blast_radius: ['checkout-service'],
              status: 'approved',
              execution_mode: 'simulated',
              created_at: new Date().toISOString(),
            },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('renders light-theme LandingPage backed by live store incidents and handles unreachable state', () => {
    vi.spyOn(useAegisStore.getState(), 'fetchSnapshot').mockResolvedValue();
    vi.spyOn(useAegisStore.getState(), 'connectSSE').mockImplementation(() => {});
    useAegisStore.setState({
      activeNav: 'landing',
      incidents: [
        {
          id: 'IR-007',
          scenario: 'Apache',
          source: 'scenario',
          severity: 'critical',
          status: 'standby',
          phase: 'ready_to_trigger',
          affected_services: ['apache-service'],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
        {
          id: 'IR-008',
          scenario: 'SSH',
          source: 'scenario',
          severity: 'critical',
          status: 'standby',
          phase: 'ready_to_trigger',
          affected_services: ['ssh-service'],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
    });

    const { rerender } = render(<App />);
    expect(screen.getByText(/AEGIS Autonomous Incident Response/i)).toBeInTheDocument();
    expect(screen.getByText(/IR-007 • Apache/i)).toBeInTheDocument();
    expect(screen.getByText(/IR-008 • SSH/i)).toBeInTheDocument();
    expect(screen.queryByText(/RegistrationController/i)).not.toBeInTheDocument();

    act(() => {
      useAegisStore.setState({ backendReachable: false, snapshotError: 'Connection refused' });
    });
    rerender(<App />);
    expect(screen.getAllByText(/BACKEND UNREACHABLE — NO DATA AVAILABLE/i).length).toBeGreaterThan(0);
  });

  it('shows HostedModeNotice only when orchestrator_mode is not trueforge and persists session dismissal', () => {
    window.sessionStorage.clear();
    useAegisStore.setState({
      health: {
        gateway: 'live',
        execution_mode: 'simulated',
        orchestrator_mode: 'trueforge',
        dependencies: {},
        timestamp: new Date().toISOString(),
      },
    });
    const { rerender } = render(<HostedModeNotice />);
    expect(screen.queryByRole('dialog', { name: /trueforge integration/i })).not.toBeInTheDocument();

    act(() => {
      useAegisStore.setState({
        health: {
          gateway: 'live',
          execution_mode: 'simulated',
          orchestrator_mode: 'stdio',
          dependencies: {},
          timestamp: new Date().toISOString(),
        },
      });
    });
    rerender(<HostedModeNotice />);

    const dialog = screen.getByRole('dialog', { name: /trueforge integration/i });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText('NOT CONNECTED')).toBeInTheDocument();
    expect(
      screen.getByText('TrueForge is not currently connected to this hosted demo.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/AEGIS currently runs on its Python reference execution pipeline/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/TrueForge runtime configuration, agent setup and MCP server integration have been implemented\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/99 Python deployment, integration and security tests passed, alongside 26 frontend tests\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/A configured TrueForge runtime, supported LLM provider, MCP endpoints and valid credentials are required to activate the integration\./i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Automated tests validate implementation and security behavior; live TrueForge connectivity on this hosted deployment has not yet been verified\./i),
    ).toBeInTheDocument();

    const link = screen.getByRole('link', { name: /view trueforge implementation on github/i });
    expect(link).toHaveAttribute('href', 'https://github.com/akhiljonnada1803-arch/AEGIS');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');

    fireEvent.click(screen.getByRole('button', { name: /close trueforge integration notice/i }));
    expect(screen.queryByRole('dialog', { name: /trueforge integration/i })).not.toBeInTheDocument();
    expect(window.sessionStorage.getItem('aegis_hosted_demo_notice_dismissed')).toBe('1');
  });
});
