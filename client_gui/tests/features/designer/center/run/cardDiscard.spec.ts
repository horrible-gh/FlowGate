import { describe, expect, it } from 'vitest'
import type { FlowGraphDefinition } from '@/features/project'
import { toFlowRun } from '@/features/project/flowRunApi'
import { toCardDiscards } from '@/features/designer/center/graph/serverFlowGraphSource'
import { flowCardMenu, type FlowCardMenuInput } from '@/features/designer/center/run/flowCardMenu'

const base: FlowCardMenuInput = {
  nodeStatus: 'open', hold: false, stored: true, lock: 'run', run: { status: 'running' }, known: true, ownership: 'graph',
  busy: false, canHold: true, canTimeMachine: true, canDiscard: true, discarded: false,
}
const menu = (change: Partial<FlowCardMenuInput> = {}) => flowCardMenu({ ...base, ...change })
const keys = (change: Partial<FlowCardMenuInput> = {}) => menu(change).map((item) => item.key)
const find = (key: string, change: Partial<FlowCardMenuInput> = {}) => menu(change).find((item) => item.key === key)

describe('the card menu: discard and discard cancel', () => {
  it('offers discard on a running card, enabled while the run locks the Flow, after the other items, as a danger', () => {
    expect(keys()).toEqual(['hold_set', 'discard'])
    expect(find('discard')).toEqual({ key: 'discard', disabled: false, reason: null, danger: true })
  })

  it.each(['review', 'pending', 'rejected', null])('offers it on a %s card too', (status) => {
    expect(find('discard', { nodeStatus: status, lock: null, run: { status: 'idle' } })?.disabled).toBe(false)
  })

  it('waits on a done card (rewind takes it back) and while another action is answered', () => {
    expect(find('discard', { nodeStatus: 'done', lock: null, run: { status: 'idle' } })).toMatchObject({ disabled: true, reason: 'done_node' })
    expect(find('discard', { busy: true })).toMatchObject({ disabled: true, reason: 'busy' })
  })

  it('a discarded card offers discard cancel and deletion but no Hold or rewind', () => {
    expect(menu({ discarded: true })).toEqual([
      { key: 'discard_cancel', disabled: false, reason: null, danger: false },
      { key: 'delete', disabled: true, reason: null, danger: true },
    ])
    expect(find('discard_cancel', { discarded: true, busy: true })).toMatchObject({ disabled: true, reason: 'busy' })
    expect(find('delete', { discarded: true, deletable: true, deleteLock: null })?.disabled).toBe(false)
    expect(find('delete', { discarded: true, deletable: true, deleteLock: 'run' })?.disabled).toBe(true)
    expect(find('delete', { discarded: true, deletable: false, deleteLock: null })?.disabled).toBe(true)
  })

  it('deletion waits for the arrows while several cards are on both sides; a lock is not worded as that', () => {
    const several = { discarded: true, deletable: true, linksAmbiguous: true }
    expect(find('delete', { ...several, deleteLock: null })).toEqual({ key: 'delete', disabled: true, reason: 'links_first', danger: true })
    expect(find('delete', { ...several, deleteLock: 'run' })).toMatchObject({ disabled: true, reason: null })
  })

  it('is not offered without the source, on an unsaved card or a v0.1 / conflicting Flow', () => {
    expect(keys({ canDiscard: false })).toEqual(['hold_set'])
    expect(keys({ canDiscard: undefined, discarded: undefined })).toEqual(['hold_set'])
    expect(keys({ stored: false })).toEqual([])
    expect(keys({ ownership: 'v01' })).toEqual([])
    expect(menu({ ownership: 'conflict', discarded: true })).toEqual([])
  })
})

describe('the wires carry discarded', () => {
  it('a run read node run', () => {
    const run = toFlowRun({ run_id: 'r1', status: 'running', node_runs: [
      { node_key: 'a', status: 'open', discarded: true }, { node_key: 'b', status: 'pending' }] })
    expect(run?.nodeRuns?.map((node) => node.discarded)).toEqual([true, undefined])
  })

  it('a Graph read, draft over revision', () => {
    const definition = {
      latestRevision: { nodes: [{ nodeKey: 'a', discarded: true }, { nodeKey: 'b', discarded: false }, { nodeKey: 'c' }] },
      draft: { nodes: [{ nodeKey: 'b', discarded: true }] },
    } as unknown as FlowGraphDefinition
    expect(toCardDiscards(definition)).toEqual({ a: true, b: true })
  })
})
