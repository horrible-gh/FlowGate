// Serves a Flow's gate run through the server's routes: the current run is read and each gate recovery is answered from one state object.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'

export interface GateNodeState {
  nodeKey: string
  status: string
  attemptId?: string | null
  gate: Record<string, unknown>
}

export interface GateRunState {
  runId: string
  status: string
  nodes: GateNodeState[]
}

/** The run as the server sends it; the gate block keeps its own keys. */
export function wireRun(state: GateRunState): Record<string, unknown> {
  return {
    run_id: state.runId,
    status: state.status,
    node_runs: state.nodes.map((node) => ({
      node_key: node.nodeKey,
      status: node.status,
      attempt_id: node.attemptId ?? null,
      gate: node.gate,
    })),
  }
}

/** The current run and the gate recoveries. `recover` answers each recovery request and may change the run it is given. */
export function serveGateRun(box: { current: GateRunState }, recover: (request: RecordedRequest) => Reply): void {
  apiFake.on('GET /api/v1/flows/:flow/runs/current', () => apiFake.ok({ run: wireRun(box.current) }))
  apiFake.on('POST /api/v1/runs/:run/nodes/:node/gate-decisions/:decision/:action', recover)
}

/** The recovery requests sent so far, oldest first. */
export function recoveryRequests(): RecordedRequest[] {
  return apiFake.requests.filter((request) => request.method === 'POST' && request.path.includes('/gate-decisions/'))
}
