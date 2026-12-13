// The run status the Center session acts on: the run read, else (that read pending or failed) the Flow's Canvas read.
//
// while the Flow's run is running, paused or stopping its structure is locked
// (run/flowRunLock.ts): no Palette drop, connection, removal, undo / redo or Verification — only viewing, panning, zooming and
// moving cards. Whatever the run's status, a done / open / review node and the execution lines into it are never
// removed and get no new line (the server's the earlier implementation judgement). The Canvas gets the same marks to draw (`runMarks`).
//
// the lock follows the Flow's confirmed run status (`runStatus`) — the run read (or a
// command's answer), else, while that read is pending or failed, the run status of the Flow's Canvas read. With neither
// (a Flow whose Canvas and run are both still unread, or whose run read failed with no Canvas shown) the status is not
// confirmed and the structure waits as if locked (`unknown`); a run last known locked stays locked. No run command goes
// until the status is confirmed. The Graph's load only adds the protected / running nodes: its loading or error never
// lifts the lock. The marks also carry the run read's node runs of the shown nodes (result integration, Hold).
import type { FlowGraph, FlowGraphRun } from './graph/flowGraph'
import type { FlowRunInfo } from './graph/flowGraphSource'
import type { FlowRunState } from './run/flowRunControl'
import { isRunLocked } from './run/flowRunLock'
import type { FlowRunStatus } from './centerSessionTypes'

export const KNOWN_NO_RUN: FlowRunStatus = Object.freeze({ run: null, known: true })

/**
 * the run the Canvas read shows, with what the run last read adds when it is the same
 * run (its band and node runs; event sequence decides which status is newer). A Canvas showing no run means no locked run.
 *
 * a Canvas read newer than the run read (by event sequence) tells the run as of itself —
 * status and the band's facts it sent (command, idle reason, executions, waiting cards) — and nothing of the older run
 * read is shown as now: its idle reason, executions or waiting cards were another moment's (a Human writing·Waiting for approval or
 * Run 1/4 beside a completed run). Of its node runs only those of nodes the Canvas sends none of (`graph`: a draft
 * view) stay, until the run read answers. Without both sequences (an older server) nothing tells which is newer: the
 * Canvas status over the run read, as before.
 */
function canvasRunInfo(shown: FlowGraphRun | null, last: FlowRunInfo | null, graph: FlowGraph | null = null): FlowRunInfo | null {
  if (shown === null) return last && !isRunLocked(last) ? last : null
  if (last?.runId === shown.runId) {
    if (last.lastEventSeq === undefined || shown.lastEventSeq === undefined) {
      return { ...last, status: shown.status, lastEventSeq: shown.lastEventSeq }
    }
    // A background Canvas read can predate a run command's response. Keep the newer server state.
    if (last.lastEventSeq >= shown.lastEventSeq) return last
    const shownNodeRuns = new Set((graph?.nodes ?? []).filter((node) => node.nodeRun).map((node) => node.id))
    const nodeRuns = last.nodeRuns?.filter((nodeRun) => !shownNodeRuns.has(nodeRun.nodeKey)) ?? []
    return { ...canvasRunFacts(shown), ...(nodeRuns.length > 0 ? { nodeRuns } : {}) }
  }
  return canvasRunFacts(shown)
}

/** the run as the Canvas read alone tells it (the band's facts only when it sent them). */
function canvasRunFacts(shown: FlowGraphRun): FlowRunInfo {
  const { runId, status, revisionNo, lastEventSeq, ...band } = shown
  return { ...band, runId, status, lastEventSeq, ...(revisionNo !== undefined ? { revisionNo } : {}), openNodeKeys: [] }
}

/** the run status the lock and the run commands follow (`available`: the source runs Flows). */
export function resolveRunStatus(available: boolean, run: FlowRunState | undefined, graph: FlowGraph | null): FlowRunStatus {
  const shown = graph?.run
  if (!available) return shown ? { run: canvasRunInfo(shown, null), known: true, gateSource: 'canvas' } : KNOWN_NO_RUN
  if (run?.readState === 'read') {
    const last = run.run
    // Conversely, a newer Canvas event must not be hidden by an older run response.
    if (shown && last?.runId === shown.runId && shown.lastEventSeq !== undefined &&
        last.lastEventSeq !== undefined && shown.lastEventSeq > last.lastEventSeq) {
      return { run: canvasRunInfo(shown, last, graph), known: true, gateSource: 'canvas' }
    }
    // The run read answered after the Canvas read it follows (every Canvas read starts one): it tells the gates.
    return { run: last, known: true }
  }
  if (shown !== undefined) {
    const last = run?.run ?? null
    // (review): the run read is pending / failed, so the Canvas read is the later one — also
    // for a gate's Git activity, which moves with no run event — unless the run last read is newer by sequence.
    const runNewer = !!shown && last?.runId === shown.runId && last.lastEventSeq !== undefined && shown.lastEventSeq !== undefined && last.lastEventSeq > shown.lastEventSeq
    return { run: canvasRunInfo(shown, last, graph), known: true, ...(runNewer ? {} : { gateSource: 'canvas' as const }) }
  }
  return { run: run?.run ?? null, known: false }
}
