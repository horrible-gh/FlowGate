import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { DRAFT_DELAY_MS, drain, editorFake } from '@testkit/seed/features/designer/center/edit/draftEditorFake'
import { draftModel, draftNode, keysOf } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('draft editor redo while a save deleting the entry is on the wire', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('a node saved as gn_b, undone and redone before the delete is answered, is saved again under a new tmp_ key', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b' } })
    await settle()
    expect(keysOf(editor.model())).toEqual(['gn_a', 'gn_b'])
    editor.undo()
    editor.flush()
    expect(saves[1].content.nodes.map((n) => n.key)).toEqual(['gn_a'])      // the delete is on the wire
    expect(editor.redo()).toBe(true)
    const restored = editor.model().nodes[1]
    expect(restored.key).toMatch(/^tmp_/)
    expect(restored.isNew).toBe(true)
    saves[1].resolve({ version: 3, keyMap: {} })
    await drain(clock)
    expect(saves).toHaveLength(3)
    expect(saves[2].version).toBe(3)
    expect(saves[2].content.nodes.map((n) => [n.key === restored.key, n.isNew])).toEqual([[false, false], [true, true]])
    expect(JSON.stringify(saves[2].content)).not.toContain('gn_b')
    saves[2].resolve({ version: 4, keyMap: { [restored.key]: 'gn_c' } })
    await settle()
    expect(keysOf(editor.model())).toEqual(['gn_a', 'gn_c'])
    expect(editor.status()).toBe('idle')
    expect(editor.undo()).toBe(true)                        // the history follows the new key
    expect(keysOf(editor.model())).toEqual(['gn_a'])
  })

  it('an edge saved as ge_e, undone and redone before the delete is answered, is saved again under a new tmp_ key', async () => {
    const { editor, saves } = editorFake(draftModel(['gn_a', 'gn_c']))
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'gn_c' } })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: { tmp_e: 'ge_e' } })
    await settle()
    editor.undo()
    editor.flush()
    expect(saves[1].content.edges).toEqual([])
    expect(editor.redo()).toBe(true)
    const restored = editor.model().edges[0]
    expect(restored.key).toMatch(/^tmp_/)
    expect(restored.isNew).toBe(true)
    saves[1].resolve({ version: 3, keyMap: {} })
    await drain(clock)
    expect(saves[2].content.edges).toEqual([{ key: restored.key, isNew: true, source: 'gn_a', target: 'gn_c' }])
    saves[2].resolve({ version: 4, keyMap: { [restored.key]: 'ge_f' } })
    await settle()
    expect(editor.model().edges.map((e) => e.key)).toEqual(['ge_f'])
    expect(editor.status()).toBe('idle')
  })

  it('an entry whose save keeps its key (the sent model still holds it) comes back under that key', async () => {
    const { editor, saves } = editorFake(draftModel(['gn_a', 'gn_b']))
    editor.apply({ type: 'remove_node', key: 'gn_b' })
    editor.undo()                                           // back in the model before anything is sent
    editor.flush()
    expect(saves[0].content.nodes.map((n) => n.key)).toEqual(['gn_a', 'gn_b'])
    editor.redo()
    editor.undo()
    expect(keysOf(editor.model())).toEqual(['gn_a', 'gn_b'])
    saves[0].resolve({ version: 2, keyMap: {} })
    await drain(clock)
    expect(editor.model().nodes.every((n) => !n.isNew)).toBe(true)
  })
})

describe('draft editor redo', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('undo then redo goes back and forth; nothing to redo before an undo', () => {
    const { editor } = editorFake()
    expect(editor.canRedo()).toBe(false)
    expect(editor.redo()).toBe(false)
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })
    expect(editor.canRedo()).toBe(false)
    expect(editor.undo()).toBe(true)
    expect(editor.undo()).toBe(true)
    expect(keysOf(editor.model())).toEqual(['gn_a'])
    expect(editor.canUndo()).toBe(false)
    expect(editor.canRedo()).toBe(true)
    expect(editor.redo()).toBe(true)
    expect(keysOf(editor.model())).toEqual(['gn_a', 'tmp_b'])
    expect(editor.redo()).toBe(true)
    expect(editor.model().edges.map((e) => e.key)).toEqual(['tmp_e'])
    expect(editor.canRedo()).toBe(false)
    expect(editor.canUndo()).toBe(true)
    expect(editor.undo()).toBe(true)                      // the redone edit can be undone again
    expect(editor.model().edges).toEqual([])
  })

  it('a redo is saved like any edit (the same debounce and whole draft)', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: {} })
    await settle()
    editor.undo()
    editor.redo()
    expect(editor.status()).toBe('pending')
    await clock.advance(DRAFT_DELAY_MS)
    expect(saves.at(-1)!.content.nodes.map((n) => n.key)).toEqual(['gn_a', 'tmp_b'])
  })

  it('a new structure edit empties the redo history', () => {
    const { editor } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.undo()
    expect(editor.canRedo()).toBe(true)
    editor.apply({ type: 'add_node', node: draftNode('tmp_c') })
    expect(editor.canRedo()).toBe(false)
    expect(editor.redo()).toBe(false)
    expect(keysOf(editor.model())).toEqual(['gn_a', 'tmp_c'])
  })

  it('a default node applied as not undoable offers neither undo nor redo', () => {
    const { editor } = editorFake(draftModel([]))
    editor.apply({ type: 'add_node', node: draftNode('tmp_d') }, false)
    expect(editor.canUndo()).toBe(false)
    expect(editor.canRedo()).toBe(false)
  })

  it('a save issuing keys renames the redo history too', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })
    await clock.advance(DRAFT_DELAY_MS)
    editor.undo()                                          // while the save runs: redo holds the tmp_ edge
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b', tmp_e: 'ge_e' } })
    await settle()
    expect(editor.redo()).toBe(true)
    // the edge is no longer in the draft, so it returns as a new one — between the renamed nodes
    expect(editor.model().edges.map((e) => [e.key.startsWith('tmp_'), e.isNew, e.source, e.target])).toEqual([[true, true, 'gn_a', 'gn_b']])
    expect(keysOf(editor.model())).toEqual(['gn_a', 'gn_b'])
  })

  it('a node removed on the server comes back under a new key and the rest of the history follows', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b', tmp_e: 'ge_e' } })
    await settle()
    editor.undo()
    editor.undo()
    await clock.advance(DRAFT_DELAY_MS)                    // the removal is stored
    saves[1].resolve({ version: 3, keyMap: {} })
    await settle()
    expect(editor.redo()).toBe(true)
    const revived = keysOf(editor.model()).find((k) => k !== 'gn_a')!
    expect(revived.startsWith('tmp_')).toBe(true)
    expect(revived).not.toBe('gn_b')
    expect(editor.redo()).toBe(true)
    const edge = editor.model().edges[0]
    expect([edge.source, edge.target, edge.isNew]).toEqual(['gn_a', revived, true])
    expect(editor.undo()).toBe(true)                       // and the history still undoes
    expect(editor.model().edges).toEqual([])
  })

  it('a conflict refuses redo; a fresh read empties both histories', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.undo()
    expect(editor.canRedo()).toBe(true)
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].reject(Object.assign(new Error('x'), { code: 'draft_version_conflict' }))
    await settle()
    expect(editor.status()).toBe('conflict')
    expect(editor.canRedo()).toBe(false)
    expect(editor.redo()).toBe(false)
    editor.reset(draftModel(['gn_x']), 5)
    expect(editor.canRedo()).toBe(false)
    expect(editor.canUndo()).toBe(false)
  })
})
