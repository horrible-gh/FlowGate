// Run control harness, a trail-recording Flow source and revision fixtures for the run and notice specs.
import { reactive } from 'vue'
import { createFlowRunControl, createFlowRunState, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftSaveResult, FlowGraphSource, FlowRunError, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'

export const idle: FlowRunInfo = { runId: 'run', status: 'idle', revisionNo: 1, openNodeKeys: [] }

/** The server's answer when the execution rules of revision 2 are still undecided. */
export const refusal = (): FlowRunError => Object.assign(new Error('Execution rules are undecided.'), {
  code: 'run_policy_undecided', status: 409,
  params: { revision_no: 2, undecided_policies: [{ policy: 'report_pair', rule_ref: 'Q-5' }] },
}) as FlowRunError

const node = (id: string) => ({
  id, kind: 'task', title: id, x: 0, y: 0, structureEditable: true,
  definition: { nodeType: 'document', docType: id === 'root' ? 'R' : 'T', paletteItemId: null, label: id, assignee: null },
})

/** A Graph Flow in draft view with two cards and one edge; its draft is version 1 on revision 1. */
export const graph = (): FlowGraph => ({
  flowId: 'f', ownership: 'graph', viewMode: 'draft', latestRevisionNo: 1, viewRevisionNo: null,
  nodes: [node('root'), node('new-card')], edges: [{ id: 'edge', source: 'root', target: 'new-card', editable: true }],
  draft: { version: 1, editable: true, confirmable: true, baseRevisionNo: 1, blockedReason: null },
  run: { ...idle },
} as FlowGraph)

export interface RunAnswers {
  check?: () => Promise<FlowRunError | null>
  saveDraft?: (version: number) => Promise<FlowDraftSaveResult>
}

/** A Flow source whose every method writes its name to `trail` (a check, a start, a confirmation...). */
export function runSource(trail: string[], answers: RunAnswers = {}): FlowGraphSource {
  return {
    isSample: false,
    loadGraph: async () => { trail.push('loadGraph'); return graph() },
    loadRun: async () => { trail.push('loadRun'); return idle },
    startRun: async () => { trail.push('start'); return { ...idle, status: 'running', revisionNo: 2 } },
    stopRun: async () => { trail.push('stop'); return idle },
    resumeRun: async () => { trail.push('resume'); return idle },
    checkRevisionAdoption: async () => { trail.push('check'); return answers.check ? answers.check() : null },
    saveDraft: async (_p, _f, version) => {
      trail.push('saveDraft')
      return answers.saveDraft ? answers.saveDraft(version) : { version: version + 1, keyMap: {} }
    },
    validateDraft: async () => ({ confirmable: true, issues: [] }),
    confirmDraft: async () => { trail.push('confirm'); return 2 },
  }
}

export interface RunControlOptions {
  status?: string | null
  draft?: boolean
  /** Whether the draft save before the check succeeds. */
  saved?: boolean
  check?: () => Promise<FlowRunError | null>
}

/** A run control for Flow f in project p; `trail` lists the source calls and the callbacks (`prepare`, `save`) in order. */
export function runControl(options: RunControlOptions = {}) {
  const { status = 'idle', draft = true, saved = true } = options
  const trail: string[] = []
  const source = runSource(trail, { check: options.check })
  const runs = reactive<Record<string, FlowRunState>>({
    f: { ...createFlowRunState(), readState: 'read', run: status ? { ...idle, status } : null },
  })
  const ctl = createFlowRunControl({
    source, projectId: () => 'p', isOpen: () => true,
    prepare: async () => { trail.push('prepare'); return true },
    hasDraftToConfirm: () => draft,
    saveDraftBeforeCheck: async () => { trail.push('save'); return saved },
    refresh: () => {},
  }, runs)
  return { ctl, trail, runs, source }
}
