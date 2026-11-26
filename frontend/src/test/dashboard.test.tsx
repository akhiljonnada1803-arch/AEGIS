import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { ApprovalQueue } from '../components/ApprovalQueue';
import { Topology3D } from '../components/Topology3D';
import { useAegisStore } from '../store/useAegisStore';

describe('AEGIS Dashboard v2', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAegisStore.setState({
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
      operatorId: 'operator-ui',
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
    const approveBtn = screen.getByRole('button', { name: /approve/i });
    await act(async () => {
      approveBtn.click();
    });

    expect(await screen.findByText(/Approval already resolved/i)).toBeInTheDocument();
  });
});
