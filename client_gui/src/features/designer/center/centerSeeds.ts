// A Flow opened right after it was created may carry a default node (`openFlow` option `seedNode`, the Shell gives a
// 요구사항 node). It is added to the Flow's draft once the first Graph read shows it empty and editable — never to a
// Flow that has nodes. F104-2: a seed still waiting (archive state unknown) stays when its tab is closed, so a tab of
// the Flow opened again places it. An Edge the work already went through (graph/edgeProgress.ts) is never removed.
import type { DraftController, DraftEditState } from './edit/draftController'
import type { CanvasNodeSpec } from './edit/draftModel'
import type { FlowGraph } from './graph/flowGraph'
import type { CenterArchive } from './centerArchive'

export interface CenterSeedDeps {
  readonly edits: Record<string, DraftEditState>
  readonly archive: Pick<CenterArchive, 'states' | 'waits' | 'isFlowReadOnly'>
  readonly drafts: Pick<DraftController, 'seed' | 'saveBeforeRunCheck'>
  readyGraph(flowId: string): FlowGraph | null
  isDisposed(): boolean
  /** A Graph read of the Flow is under way. */
  isReading(flowId: string): boolean
  hasTab(flowId: string): boolean
}

export type CenterSeeds = ReturnType<typeof createCenterSeeds>

export function createCenterSeeds(deps: CenterSeedDeps) {
  const { edits, archive, drafts, readyGraph } = deps
  // default nodes of just created Flows, until their Graph is first shown (kept over a tab close, see placeSeed).
  const seeds = new Map<string, CanvasNodeSpec>()
  // F104-2: Flows whose default card's first draft save failed; the save notice goes once the draft is saved.
  const seedSaves = new Set<string>()

  /**
   * F104-2: a just created Flow's default node (`seeds`). It goes onto the Flow's draft only once
   * the Flow is known not archived: while the archive read has not answered, the Flow is read only
   * (`isFlowReadOnly`) and the node would be refused without a word. So the seed stays and waits for
   * that read; an archived Flow gets no node. Placing it, or its save, failing is told on the Canvas
   * (the draft notice) instead of passing quietly. Never a second node: only on a Graph with nothing
   * on it and no saved draft.
   */
  function placeSeed(flowId: string, graph: FlowGraph) {
    const seed = seeds.get(flowId)
    if (!seed) return
    if (!(graph.draft?.editable === true && graph.draft.version === 0 && graph.nodes.length === 0)) {
      seeds.delete(flowId)
      return
    }
    if (archive.isFlowReadOnly(flowId)) {
      if (archive.states[flowId] === true) {
        seeds.delete(flowId)
        return
      }
      const answered = archive.waits.get(flowId)
      if (answered) {
        void answered.then(() => {
          if (deps.isDisposed() || seeds.get(flowId) !== seed) return
          // A read under way places it when it shows the Graph, or resumes it here when it fails (readGraph).
          if (!deps.isReading(flowId)) resumeSeed(flowId)
        })
        return
      }
      seeds.delete(flowId)
      seedFailed(flowId, 'default_card_archive_unknown')
      return
    }
    seeds.delete(flowId)
    if (!drafts.seed(flowId, seed)) {
      seedFailed(flowId, 'default_card_not_placed')
      return
    }
    void drafts.saveBeforeRunCheck(flowId).then((saved) => {
      if (saved) return
      // The card is on the Canvas and the editor keeps retrying: told as not saved yet, not as missing.
      seedSaves.add(flowId)
      seedFailed(flowId, 'default_card_save_failed')
      if (edits[flowId]?.status === 'idle') seedSaveSettled(flowId)
    })
  }

  /**
   * F104-2: a read shows cards on the Flow (e.g. the late commit of a lost seed save): a notice that the default card is
   * missing is not true any more. The save notice is left to seedSaveSettled (a busy editor shows its unsaved card).
   */
  function dropSeedNotice(flowId: string) {
    const edit = edits[flowId]
    const notice = edit ? edit.notice : null
    if (!edit || !notice || notice.kind !== 'error' || !notice.code.startsWith('default_card_') || notice.code === 'default_card_save_failed') return
    if ((readyGraph(flowId)?.nodes.length ?? 0) > 0) edit.notice = null
  }

  /** F104-2: a waiting seed goes onto the Graph shown now (no read under way will show another). */
  function resumeSeed(flowId: string) {
    const shown = readyGraph(flowId)
    if (shown && seeds.has(flowId)) placeSeed(flowId, shown)
  }

  /**
   * F104-2: the draft of a Flow whose default card's first save failed has nothing waiting or refused any more (the
   * editor's retry was stored, or a read reset it). The save notice goes: with a card on the Canvas nothing is missing;
   * without one the card is told missing (drag it from the Palette). A notice of another action is left as it is.
   */
  function seedSaveSettled(flowId: string) {
    if (!seedSaves.delete(flowId)) return
    const edit = edits[flowId]
    const notice = edit ? edit.notice : null
    if (!edit || !notice || notice.kind !== 'error' || notice.code !== 'default_card_save_failed') return
    edit.notice = (readyGraph(flowId)?.nodes.length ?? 0) > 0 ? null : { kind: 'error', code: 'default_card_not_placed' }
  }

  function seedFailed(flowId: string, code: string) {
    const edit = edits[flowId]
    if (edit && deps.hasTab(flowId)) edit.notice = { kind: 'error', code }
  }

  return {
    set: (flowId: string, seed: CanvasNodeSpec) => { seeds.set(flowId, seed) },
    placeSeed,
    dropSeedNotice,
    resumeSeed,
    seedSaveSettled,
    forgetSave: (flowId: string) => { seedSaves.delete(flowId) },
    clear: () => {
      seeds.clear()
      seedSaves.clear()
    },
  }
}
