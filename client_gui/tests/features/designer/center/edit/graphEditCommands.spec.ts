import { describe, expect, it } from 'vitest'
import { applyCommand, applyCommands, applyCommandsWithUndo, reviveCommands } from '@/features/designer/center/edit/graphEditCommands'
import { draftNode, draftModel } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('edit commands', () => {
  it('add / connect / disconnect each answer their undo', () => {
    const added = applyCommand(draftModel(['gn_a']), { type: 'add_node', node: draftNode('tmp_b') })!
    expect(added.model.nodes.map((n) => n.key)).toEqual(['gn_a', 'tmp_b'])
    expect(added.undo).toEqual([{ type: 'remove_node', key: 'tmp_b' }])
    const linked = applyCommand(added.model, { type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } })!
    expect(applyCommands(linked.model, linked.undo)).toEqual(added.model)
    expect(applyCommand(linked.model, { type: 'disconnect', key: 'nope' })).toBeNull()
    expect(applyCommand(added.model, { type: 'connect', edge: { key: 'x', isNew: true, source: 'gn_a', target: 'missing' } })).toBeNull()
  })

  it('removing a node takes its edges and its undo brings both back', () => {
    const start = draftModel(['gn_a', 'gn_b', 'gn_c'], [['gn_a', 'gn_b'], ['gn_b', 'gn_c']])
    const removed = applyCommand(start, { type: 'remove_node', key: 'gn_b' })!
    expect(removed.model.edges).toEqual([])
    expect(applyCommands(removed.model, removed.undo)).toEqual({ nodes: [start.nodes[0], start.nodes[2], start.nodes[1]], edges: start.edges })
  })

  it('an undo re-adding nodes whose removal was saved brings them back as new nodes', () => {
    let n = 0
    const revived = reviveCommands(
      [{ type: 'add_node', node: draftNode('gn_b') }, { type: 'connect', edge: { key: 'ge_1', isNew: false, source: 'gn_a', target: 'gn_b' } }],
      new Set(['gn_a']),
      () => `tmp_r${++n}`,
    )
    expect(revived).toEqual([
      { type: 'add_node', node: { ...draftNode('gn_b'), key: 'tmp_r1', isNew: true } },
      { type: 'connect', edge: { key: 'tmp_r2', isNew: true, source: 'gn_a', target: 'tmp_r1' } },
    ])
  })
})

describe('applyCommandsWithUndo', () => {
  it('answers the commands that restore the start model, last command first', () => {
    const start = draftModel(['gn_a'])
    const applied = applyCommandsWithUndo(start, [
      { type: 'add_node', node: draftNode('tmp_b') },
      { type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_a', target: 'tmp_b' } },
    ])!
    expect(applied.undo.map((c) => c.type)).toEqual(['disconnect', 'remove_node'])
    expect(applyCommandsWithUndo(applied.model, applied.undo)!.model).toEqual(start)
    expect(applyCommandsWithUndo(start, [{ type: 'remove_node', key: 'nope' }])).toBeNull()
  })
})
