// Server replies of a Flow run under the phase contract: step or full start, pause, resume, stop (which first reports stopping).
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'

export interface PhaseRun {
  run_id: string
  flow_id: string
  revision_no: number
  status: string
  mode: string
  open_node_keys: string[]
  last_event_seq: number
}

export interface PhaseRunReplies {
  /** The current run of each Flow, by Flow id. Set one to start a test with a run in progress. */
  runs: Map<string, PhaseRun>
  /** The requests it answered, as `GET current <flow>` and `POST <mode or action> <flow or run>` lines, in order. */
  calls: string[]
  /** The next start request is refused with this error code (once). */
  refuse: (code: string) => void
  routes: { current: RouteHandle; start: RouteHandle; pause: RouteHandle; resume: RouteHandle; stop: RouteHandle }
}

const answer = (run: PhaseRun | null): Reply => apiFake.ok({ ok: true, run: run ? { ...run, node_runs: [] } : null })

/** Answer the run routes of any Flow with an in-memory run per Flow. */
export function phaseRunReplies(): PhaseRunReplies {
  const runs = new Map<string, PhaseRun>()
  const calls: string[] = []
  let refused: string | null = null

  const control = (action: 'pause' | 'resume' | 'stop') =>
    apiFake.on(`POST /api/v1/runs/:run/${action}`, (request) => {
      const id = decodeURIComponent(request.path.split('/')[4] ?? '')
      const run = [...runs.values()].find((candidate) => candidate.run_id === id)
      if (!run) return { kind: 'response', status: 404, data: { ok: false, error: { code: 'run_not_found', message: 'run_not_found', params: {} } } }
      calls.push(`POST ${action} ${id}`)
      run.status = action === 'pause' ? 'paused' : action === 'resume' ? 'running' : 'stopping'
      run.last_event_seq++
      return answer(run)
    })

  return {
    runs,
    calls,
    refuse: (code) => {
      refused = code
    },
    routes: {
      current: apiFake.on('GET /api/v1/flows/:flow/runs/current', (request) => {
        const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
        calls.push(`GET current ${flowId}`)
        return answer(runs.get(flowId) ?? null)
      }),
      start: apiFake.on('POST /api/v1/flows/:flow/runs', (request) => {
        const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
        const mode = String((request.body as { mode?: unknown } | null)?.mode)
        calls.push(`POST ${mode} ${flowId}`)
        if (refused) {
          const code = refused
          refused = null
          return { kind: 'response', status: 409, data: { ok: false, error: { code, message: code, params: {} } } }
        }
        const run: PhaseRun = { run_id: 'run_1', flow_id: flowId, revision_no: 1, status: 'running', mode, open_node_keys: [], last_event_seq: 1 }
        runs.set(flowId, run)
        return answer(run)
      }),
      pause: control('pause'),
      resume: control('resume'),
      stop: control('stop'),
    },
  }
}
