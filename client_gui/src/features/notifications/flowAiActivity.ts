import type { FlowQaResponder } from '@/features/project/types'

// what the bell tells of the AIs working in the open Flows, from each Flow's run as the
// Designer reads it (the run read, which whoever may read the Flow gets, not only who started it):
// - `active`: an AI works in one of them — the run's AI executions (running), or an AI holds a card's question (its
//   responder answers, or one is about to start / retry: `qa_responding`, `qa_responders`). The bell icon then carries
//   a progress mark; nothing is stored and no read of its own is made.
// - `qaResponders`: the Q-answer AIs as the run tab lists them, "<card name> · Q Answer" (the server's label) with their
//   Flow, one row per question, in the open tabs' order.
// The Flows not open in this Designer come from the read over every readable project (`mergeFlowAiActivity`,
// `useProjectFlowActivity`).

/** what this reads of a Flow's run (FlowRunInfo fits). */
export interface FlowActivityRun {
  readonly status: string
  readonly runningExecutionCount?: number
  readonly qaResponding?: boolean
  readonly qaResponders?: readonly FlowQaResponder[]
}

export interface FlowActivityEntry {
  readonly flowId: string
  readonly flowName: string
  readonly projectId?: string | null
  readonly projectName?: string | null
  readonly run: FlowActivityRun | null | undefined
}

/** one Q-answer AI row of the run tab. */
export interface QaResponderRow extends FlowQaResponder {
  /** unique per row: the Flow and the question. */
  readonly key: string
  readonly flowId: string
  readonly flowName: string
  readonly projectId: string | null
  readonly projectName: string | null
}

export interface FlowAiActivity {
  readonly active: boolean
  readonly qaResponders: readonly QaResponderRow[]
}

export const NO_FLOW_AI_ACTIVITY: FlowAiActivity = Object.freeze({ active: false, qaResponders: Object.freeze([]) as readonly QaResponderRow[] })

/** An AI works in this run now (its executions, or an AI holding a card's question). */
export function runHasWorkingAi(run: FlowActivityRun | null | undefined): boolean {
  if (!run) return false
  return (run.runningExecutionCount ?? 0) > 0 || run.qaResponding === true || (run.qaResponders?.length ?? 0) > 0
}

export function flowAiActivity(entries: readonly FlowActivityEntry[]): FlowAiActivity {
  let active = false
  const rows: QaResponderRow[] = []
  const seen = new Set<string>()
  for (const entry of entries) {
    if (!runHasWorkingAi(entry.run)) continue
    active = true
    for (const responder of entry.run?.qaResponders ?? []) {
      const key = `${entry.flowId}:${responder.itemId ?? `${responder.nodeKey}:${responder.seq ?? ''}`}`
      if (seen.has(key)) continue
      seen.add(key)
      rows.push({ ...responder, key, flowId: entry.flowId, flowName: entry.flowName,
        projectId: entry.projectId ?? null, projectName: entry.projectName ?? null })
    }
  }
  return active ? { active, qaResponders: rows } : NO_FLOW_AI_ACTIVITY
}

/** what `mergeFlowAiActivity` reads of the account-wide activity (notificationApi `ProjectFlowActivity` fits). */
export interface ProjectActivityFacts {
  readonly flows: readonly { readonly flowId: string; readonly aiRuns: number }[]
  readonly responders: readonly (FlowQaResponder & {
    readonly flowId: string
    readonly flowTitle: string | null
    readonly projectId: string | null
    readonly projectName: string | null
  })[]
}

/**
 * the bell's activity over every project the person may read: the open Flows' run reads (`open`, which
 * also tell a responder about to start or waiting for its retry) joined with the account-wide read
 * (`/ai-invoke/flow-activity`, `readable`), so a Flow nobody opened in this Designer still shows its working
 * AI and its "<card name> · Q Answer" rows. The server names each row's Flow and project; a responder
 * already listed by an open Flow's run read (same Flow and responder run, or same card and question) is listed once.
 */
export function mergeFlowAiActivity(open: FlowAiActivity, readable: ProjectActivityFacts | null | undefined): FlowAiActivity {
  if (!readable) return open
  const rows: QaResponderRow[] = [...open.qaResponders]
  const known = (flowId: string, responder: FlowQaResponder) => rows.some((row) => row.flowId === flowId && (
    (!!responder.responderRunId && row.responderRunId === responder.responderRunId)
    || (!!responder.nodeKey && row.nodeKey === responder.nodeKey && responder.seq !== null && row.seq === responder.seq)))
  for (const responder of readable.responders) {
    if (known(responder.flowId, responder)) continue
    const { flowId, flowTitle, ...fields } = responder
    rows.push({ ...fields, key: `${flowId}:run:${responder.responderRunId ?? `${responder.nodeKey}:${responder.seq ?? ''}`}`, flowId, flowName: flowTitle ?? flowId })
  }
  const active = open.active || rows.length > 0 || readable.flows.some((flow) => flow.aiRuns > 0)
  return active ? { active, qaResponders: rows } : NO_FLOW_AI_ACTIVITY
}
