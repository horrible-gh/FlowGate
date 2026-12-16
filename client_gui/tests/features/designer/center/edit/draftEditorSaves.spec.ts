import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { DRAFT_DELAY_MS, editorFake } from '@testkit/seed/features/designer/center/edit/draftEditorFake'
import { draftModel, draftNode } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('draft editor saves', () => {
  let clock: FakeClock
  beforeEach(() => {
    clock = fakeClock()
  })

  it('batches edits, keeps one save on the wire and sends the next with the answered version', async () => {
    const { editor, saves, keys } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })
    expect(editor.status()).toBe('pending')
    expect(editor.busy()).toBe(true)
    await clock.advance(DRAFT_DELAY_MS)
    expect(saves).toHaveLength(1)
    expect(saves[0].version).toBe(1)
    expect(saves[0].content.nodes.map((n) => n.key)).toEqual(['gn_a', 'tmp_b'])
    editor.apply({ type: 'add_node', node: draftNode('tmp_c') })
    await clock.advance(DRAFT_DELAY_MS)
    expect(saves).toHaveLength(1)                         // still one on the wire
    saves[0].resolve({ version: 2, keyMap: { tmp_b: 'gn_b', tmp_e: 'ge_e' } })
    await settle()
    expect(keys).toEqual([{ tmp_b: 'gn_b', tmp_e: 'ge_e' }])
    expect(saves).toHaveLength(2)
    expect(saves[1].version).toBe(2)
    expect(saves[1].content.nodes.map((n) => [n.key, n.isNew])).toEqual([['gn_a', false], ['gn_b', false], ['tmp_c', true]])
    expect(saves[1].content.edges).toEqual([{ key: 'ge_e', isNew: false, source: 'gn_a', target: 'gn_b' }])
    saves[1].resolve({ version: 3, keyMap: { tmp_c: 'gn_c' } })
    await settle()
    expect(editor.status()).toBe('idle')
    expect(editor.version()).toBe(3)
    expect(editor.busy()).toBe(false)
  })

  it('a conflict stops saving and refuses edits until a fresh read resets it', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    const settled = editor.settled()
    saves[0].reject(Object.assign(new Error('x'), { code: 'draft_version_conflict' }))
    expect(await settled).toBe(false)
    expect(editor.status()).toBe('conflict')
    expect(editor.errorCode()).toBe('draft_version_conflict')
    expect(editor.apply({ type: 'add_node', node: draftNode('tmp_c') })).toBe(false)
    expect(editor.canUndo()).toBe(false)
    editor.reset(draftModel(['gn_x']), 5)
    expect(editor.status()).toBe('idle')
    expect(editor.apply({ type: 'remove_node', key: 'gn_x' })).toBe(true)
    await clock.advance(999)
    expect(saves).toHaveLength(1)
    await clock.advance(1)
    expect(saves[1].version).toBe(5)
    saves[1].resolve({ version: 6, keyMap: {} })
    await settle()
    expect(editor.status()).toBe('idle')
  })

  // Product bug: a refused save stays 'pending' because the retry schedule overwrites the 'error' status.
  it.fails('product bug: a failed save shows error, and the next edit is sent after the normal save delay', async () => {
    const { editor, saves } = editorFake()
    editor.apply({ type: 'add_node', node: draftNode('tmp_b') })
    await clock.advance(DRAFT_DELAY_MS)
    saves[0].reject(new Error('network'))
    await settle()
    expect(editor.status()).toBe('error')
    expect(editor.errorCode()).toBe('save_failed')
    expect(editor.undo()).toBe(true)
    expect(editor.model().nodes.map((n) => n.key)).toEqual(['gn_a'])
    await clock.advance(DRAFT_DELAY_MS)
    expect(saves).toHaveLength(2)
    expect(saves[1].content.nodes.map((n) => n.key)).toEqual(['gn_a'])
  })
})
