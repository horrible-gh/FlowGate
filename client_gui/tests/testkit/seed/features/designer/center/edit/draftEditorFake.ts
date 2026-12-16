// A draft editor whose saves are held by the test, with the keys and placements it reports, for the draft editor specs.
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createDraftEditor, type DraftEditor } from '@/features/designer/center/edit/draftEditor'
import type { DraftModel } from '@/features/designer/center/edit/draftModel'
import type { NodePlacement } from '@/features/designer/center/edit/editHistory'
import type { FlowDraftContent, FlowDraftSaveResult } from '@/features/designer/center/graph/flowGraphSource'
import { draftModel } from '@testkit/seed/features/designer/center/edit/draftFixtures'

/** The delay the draft editor specs give the editor before a waiting save goes out. */
export const DRAFT_DELAY_MS = 100

/** A save on the wire, answered by the test. */
export interface HeldSave {
  version: number
  content: FlowDraftContent
  resolve(result: FlowDraftSaveResult): void
  reject(error: unknown): void
}

/** An editor over `start` (default: one node `gn_a`) whose saves wait in `saves`; `placed` records each move step. */
export function editorFake(start: DraftModel = draftModel(['gn_a']), version = 1, placeAnswer = true): {
  editor: DraftEditor
  saves: HeldSave[]
  keys: Array<Record<string, string>>
  placed: NodePlacement[][]
} {
  const saves: HeldSave[] = []
  const keys: Array<Record<string, string>> = []
  const placed: NodePlacement[][] = []
  const editor = createDraftEditor(start, version, {
    save: (v, content) => new Promise((resolve, reject) => saves.push({ version: v, content, resolve, reject })),
    onKeys: (keyMap) => keys.push({ ...keyMap }),
    onChange: () => {},
    onMove: (placements) => {
      placed.push(placements)
      return placeAnswer
    },
    delayMs: DRAFT_DELAY_MS,
  })
  return { editor, saves, keys, placed }
}

/** Runs the editor's save delay on the fake clock and lets the answers settle. */
export async function drain(clock: FakeClock): Promise<void> {
  await clock.advance(DRAFT_DELAY_MS)
  await settle()
}
