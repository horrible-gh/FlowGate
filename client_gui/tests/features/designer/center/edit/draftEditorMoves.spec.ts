import { beforeEach, describe, expect, it } from 'vitest'
import { createDraftEditor } from '@/features/designer/center/edit/draftEditor'
import type { NodePlacement } from '@/features/designer/center/edit/editHistory'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { DRAFT_DELAY_MS, drain, editorFake } from '@testkit/seed/features/designer/center/edit/draftEditorFake'
import { draftModel, draftNode, moveOf } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('draft editor — move entries on the same stack', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('a recorded move is undone to `from` and redone to `to` through onMove, and saves no draft', async () => {
    const { editor, saves, placed } = editorFake()
    expect(editor.canUndo()).toBe(false)
    expect(editor.record([moveOf('gn_a', [0, 320], [400, 100]), moveOf('doc:x', [10, 10], [20, 20])])).toBe(true)
    expect(editor.canUndo()).toBe(true)
    expect(editor.undo()).toBe(true)
    expect(placed.at(-1)).toEqual([{ nodeId: 'gn_a', x: 0, y: 320 }, { nodeId: 'doc:x', x: 10, y: 10 }])
    expect([editor.canUndo(), editor.canRedo()]).toEqual([false, true])
    expect(editor.redo()).toBe(true)
    expect(placed.at(-1)).toEqual([{ nodeId: 'gn_a', x: 400, y: 100 }, { nodeId: 'doc:x', x: 20, y: 20 }])
    expect([editor.canUndo(), editor.canRedo()]).toEqual([true, false])
    await drain(clock)
    expect(saves).toHaveLength(0)
    expect(editor.status()).toBe('idle')
    expect(editor.record([])).toBe(false)
  })

  it('structure edits and moves step back and forth in the order they were made', () => {
    const { editor, placed } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b', 500, 40) })
    editor.record([moveOf('tmp_b', [500, 40], [600, 80])])
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })
    const state = () => [editor.model().nodes.map((n) => n.key), editor.model().edges.map((e) => e.key)]
    expect(editor.undo()).toBe(true)                                  // the connect
    expect(state()).toEqual([['gn_a', 'tmp_b'], []])
    expect(editor.undo()).toBe(true)                                  // the move
    expect(placed).toEqual([[{ nodeId: 'tmp_b', x: 500, y: 40 }]])
    expect(editor.undo()).toBe(true)                                  // the add
    expect(state()).toEqual([['gn_a'], []])
    expect(editor.canUndo()).toBe(false)
    expect(editor.redo()).toBe(true)
    expect(state()).toEqual([['gn_a', 'tmp_b'], []])
    expect(editor.redo()).toBe(true)
    expect(placed.at(-1)).toEqual([{ nodeId: 'tmp_b', x: 600, y: 80 }])
    expect(editor.redo()).toBe(true)
    expect(state()).toEqual([['gn_a', 'tmp_b'], ['tmp_e']])
    expect(editor.canRedo()).toBe(false)
  })

  it('a new structure edit or a new move empties redo', () => {
    const { editor } = editorFake()
    editor.record([moveOf('gn_a', [0, 320], [1, 1])])
    editor.undo()
    expect(editor.canRedo()).toBe(true)
    editor.record([moveOf('gn_a', [0, 320], [2, 2])])
    expect(editor.canRedo()).toBe(false)
    editor.undo()
    editor.apply({ type: 'add_node', node: draftNode('tmp_c') })
    expect(editor.canRedo()).toBe(false)
  })

  it('a save answering the key of a moved new node renames it in the move entries', async () => {
    const { editor, saves, placed } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b', 500, 40) })
    editor.record([moveOf('tmp_b', [500, 40], [600, 80])])
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b' } })
    await settle()
    editor.undo()
    expect(placed.at(-1)).toEqual([{ nodeId: 'gn_b', x: 500, y: 40 }])
    editor.redo()
    expect(placed.at(-1)).toEqual([{ nodeId: 'gn_b', x: 600, y: 80 }])
  })

  it('a node revived under a new key takes its moves along (the other history follows the rename)', async () => {
    const { editor, saves, placed } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b', 500, 40) })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b' } })
    await settle()
    editor.record([moveOf('gn_b', [500, 40], [600, 80])])
    editor.undo()                                                     // the move
    editor.undo()                                                     // the add: gn_b is deleted ...
    await clock.advance(DRAFT_DELAY_MS)
    saves[1].resolve({ version: 3, keyMap: {} })                      // ... and that is stored
    await settle()
    expect(editor.redo()).toBe(true)                                  // gn_b comes back under a new key
    const revived = editor.model().nodes[1].key
    expect(revived).toMatch(/^tmp_/)
    expect(editor.redo()).toBe(true)
    expect(placed.at(-1)).toEqual([{ nodeId: revived, x: 600, y: 80 }])
  })

  it('a move whose cards are all gone is dropped; a reset or a conflict ends the move history too', async () => {
    const gone = editorFake(draftModel(['gn_a']), 1, false)
    gone.editor.record([moveOf('gone', [0, 0], [5, 5])])
    expect(gone.editor.undo()).toBe(false)
    expect([gone.editor.canUndo(), gone.editor.canRedo()]).toEqual([false, false])

    const { editor, saves } = editorFake()
    editor.record([moveOf('gn_a', [0, 320], [5, 5])])
    editor.reset(draftModel(['gn_a']), 4)
    expect([editor.canUndo(), editor.canRedo()]).toEqual([false, false])
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].reject({ code: 'draft_version_conflict' })
    await settle()
    expect(editor.status()).toBe('conflict')
    expect(editor.record([moveOf('gn_a', [0, 320], [9, 9])])).toBe(false)
    expect(editor.canUndo()).toBe(false)
  })

  it('place() keeps the draft positions where the cards are, so a removed card comes back there', () => {
    const { editor } = editorFake(draftModel(['gn_a', 'gn_b']))
    editor.place([{ nodeId: 'gn_b', x: 700, y: 90 }, { nodeId: 'doc:none', x: 1, y: 1 }])
    editor.apply({ type: 'remove_node', key: 'gn_b' })
    editor.undo()
    expect(editor.model().nodes.find((n) => n.key === 'gn_b')).toMatchObject({ x: 700, y: 90 })
  })

  it('an editor without save keeps moves only: no structure edit applies', () => {
    const placed: NodePlacement[][] = []
    const editor = createDraftEditor({ nodes: [], edges: [] }, 0, { onKeys: () => {}, onChange: () => {}, onMove: (p) => placed.push(p) > 0 })
    expect(editor.apply({ type: 'add_node', node: draftNode('tmp_x') })).toBe(false)
    expect(editor.record([moveOf('doc:a', [0, 0], [50, 60])])).toBe(true)
    expect(editor.undo()).toBe(true)
    expect(editor.redo()).toBe(true)
    expect(placed).toEqual([[{ nodeId: 'doc:a', x: 0, y: 0 }], [{ nodeId: 'doc:a', x: 50, y: 60 }]])
    expect(editor.busy()).toBe(false)
  })
})
