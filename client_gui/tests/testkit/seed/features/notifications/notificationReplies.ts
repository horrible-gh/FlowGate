// Test data and server replies of the notification routes: running and paused AI runs, the AI feed, the open
// question snapshot, the waiting merges and the detail of one finished run.
import { apiFake, type ReplyInput, type RouteHandle } from '@testkit/network/apiFake'

/** The names the server puts on every item: the first Flow of the project `p`, and a Flow of another project. */
export const alphaPlace = { project_id: 'p', project_name: 'Alpha', flow_title: 'First Flow' }
export const betaPlace = { project_id: 'q', project_name: 'Beta', flow_title: 'Beta Flow' }

/** One live run of the first Flow as the server lists it. */
export const liveRun = {
  ...alphaPlace,
  run_id: 'run/1',
  group_id: 'p.m.1',
  doc_ref: 'p.m.1.0001-T',
  status: 'running',
  mode: 'continuous',
  provider: { name: 'Provider' },
  docs_target: 4,
  docs_reached_so_far: 2,
}

/** The run list: the live run, a finished run (not listed) and one paused Flow. */
export const activeRunsBody = {
  runs: [liveRun, { ...liveRun, run_id: 'finished', status: 'finished' }],
  paused: [
    { ...alphaPlace, flow_title: 'Paused Flow', group_id: 'p.m.2', doc_ref: 'p.m.2.0001-T', mode: 'continuous', docs_target: 3, docs_reached: 1, stop_reason: 'Waiting for an answer' },
  ],
}

export const noActiveRuns = { runs: [], paused: [] }

/** A finished AI run as the feed lists it. */
export const finishedAiRun = { project_id: 'p', project_name: 'Alpha', run_id: 'done', doc_ref: 'p.m.1.0002-TR', doc_title: 'Report', succeeded: true, last_message_excerpt: 'Saved' }

export const feedBody = { ai_invoke_runs: { items: [finishedAiRun] } }

export const emptyFeedBody = { ai_invoke_runs: { items: [] } }

/** The row of the complete open-question snapshot. */
export const openQuestionRow = { ...alphaPlace, doc_id: 'p.m.1.0001-T', seq: 1, title: 'Instruction', type_code: 'T' }

/** A finished run as the AI tab lists it (finished one minute before 2026-11-15T12:35:00Z). */
export const aiRunRow = {
  run_id: 'run/1',
  doc_ref: 'p.m.1.0002-TR',
  doc_title: 'Report',
  succeeded: true,
  last_message_excerpt: 'Saved',
  finished_at: '2026-11-15T12:34:00Z',
}

/** The stored detail of that run. */
export const aiRunDetail = {
  ...aiRunRow,
  provider_name: 'AI One',
  stop_reason: 'Complete',
  last_message: 'Full result',
}

export interface NotificationRoutes {
  detail: RouteHandle
  active: RouteHandle
  feed: RouteHandle
  questions: RouteHandle
  merges: RouteHandle
}

export interface NotificationReplies {
  detail?: ReplyInput
  active?: ReplyInput
  feed?: ReplyInput
  questions?: ReplyInput
  merges?: ReplyInput
}

/**
 * Answer every read of the notification popover: runs, feed, open questions, waiting merges and the detail of a run.
 * Give a reply to change one of them; register a later route with `apiFake.on` to change it after the screen is open.
 */
export function serveNotifications(replies: NotificationReplies = {}): NotificationRoutes {
  // The detail route is registered first: a later route wins, so `active-all` is not taken for a run id.
  const detail = apiFake.on('GET /api/v1/ai-invoke/:id', replies.detail ?? apiFake.ok(aiRunDetail))
  return {
    detail,
    active: apiFake.on('GET /api/v1/ai-invoke/active-all', replies.active ?? apiFake.ok(activeRunsBody)),
    feed: apiFake.on('GET /api/v1/notifications', replies.feed ?? apiFake.ok(feedBody)),
    questions: apiFake.on('GET /api/v1/q', replies.questions ?? apiFake.ok({ items: [openQuestionRow] })),
    merges: apiFake.on('GET /api/v1/merge-items', replies.merges ?? apiFake.ok({ items: [] })),
  }
}
