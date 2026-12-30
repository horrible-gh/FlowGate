/**
 * The kind switch in the start card's context menu: where it stands and how it is named, when it waits and why, on which
 * cards it is absent, and that a click switches once. The Center session gets the switch as the Designer Shell lends it.
 */
import { describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { flowCardMenu, type FlowCardMenuInput } from '@/features/designer/center/run/flowCardMenu'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { card, graphOf, mountHarness } from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import { closeWithEscape, item, items, itemTexts, menuEl, press, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'
import {
  FLOW, ROOT_B, ROOT_R, judgedRefusal, kindSwitchServer, type KindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { SWITCH_ID } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const TO_BUG = 'node.run.switchToBug'
const TO_REQUIREMENT = 'node.run.switchToRequirement'

/** A confirmed Flow: its start card, bound to the root the server has now, and a work card. */
function confirmedFlow(server: KindSwitchServer, over: Partial<FlowGraph> = {}): FlowGraph {
  const [docId, root] = [...server.docs.entries()][0]!
  const definition = { paletteItemId: null, assignee: null, nodeType: 'document' }
  return {
    flowId: FLOW,
    ownership: 'graph',
    viewMode: 'revision',
    viewRevisionNo: 2,
    latestRevisionNo: 2,
    draft: null,
    nodes: [
      { id: 'gn_start', kind: 'requirement', title: 'Start', x: 0, y: 0, definition: { ...definition, docType: 'R', label: 'Start', rootBound: true },
        document: { docId, typeCode: root.typeCode, seq: 1, title: 'Start', docReviewStatus: null, status: 'draft', supersedes: [] } },
      { id: 'gn_work', kind: 'task', title: 'Work', x: 300, y: 0, definition: { ...definition, docType: 'T', label: 'Work', rootBound: false },
        document: { docId: `${FLOW}.0002-T`, typeCode: 'T', seq: 2, title: 'Work', docReviewStatus: null, status: 'draft', supersedes: [] } },
    ],
    edges: [{ id: 'ge_1', source: 'gn_start', target: 'gn_work', edgeClass: 'execution' }],
    ...over,
  } as unknown as FlowGraph
}

async function mountFlow(over: Partial<FlowGraph> = {}, server = kindSwitchServer()) {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  let reads = 0
  const harness = await mountHarness({
    flows: [FLOW],
    server: true,
    kindSwitch: true,
    source: { loadGraph: async () => { reads += 1; return confirmedFlow(server, over) } },
  })
  const openMenu = async (id = 'gn_start') => {
    rightClick(card(harness.w, id))
    await settle(3)
  }
  return { ...harness, server, frames, openMenu, graphReads: () => reads }
}

const keys = () => items().map((entry) => entry.dataset.key)
const words = (key: string) => itemTexts()[keys().indexOf(key)]

describe('the kind switch in the start card menu', () => {
  it('stands between Copy ID and Hold and names the kind it switches to', async () => {
    const { openMenu } = await mountFlow()
    await openMenu()
    expect(keys()).toEqual(['node.detail', 'node.copy', 'node.copyId', TO_BUG, 'node.run.holdSet', 'node.delete'])
    expect(words(TO_BUG)).toBe('⇄ 버그로 전환')
    expect(item(TO_BUG).getAttribute('aria-disabled')).toBe('false')
  })

  it('names the way back on a bug root', async () => {
    const server = kindSwitchServer()
    server.docs.clear()
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const { openMenu } = await mountFlow({}, server)
    await openMenu()
    expect(words(TO_REQUIREMENT)).toBe('⇄ 요구사항으로 전환')
    expect(keys()).not.toContain(TO_BUG)
  })

  it.each([
    ['flow_ai_running', 'AI 실행 중'],
    ['group_ai_running', 'AI 실행 중'],
    ['flow_test_running', '테스트 실행 중'],
    ['flow_merging', '병합 중'],
    ['flow_question_open', '답할 질문 있음'],
  ])('is dimmed with its one reason while the server judges %s, and runs nothing', async (code, reason) => {
    const server = kindSwitchServer()
    server.judgement = judgedRefusal(code)
    const { openMenu } = await mountFlow({}, server)
    await openMenu()
    expect(words(TO_BUG)).toBe(`⇄ 버그로 전환 — ${reason}`)
    expect(item(TO_BUG).getAttribute('aria-disabled')).toBe('true')
    press(item(TO_BUG))
    await settle(2)
    expect(server.converts()).toEqual([])
  })

  it('is released in the open menu when the question is answered, and reads nothing once the menu is closed', async () => {
    const clock = fakeClock()
    const server = kindSwitchServer()
    server.judgement = judgedRefusal('flow_question_open')
    const { openMenu, frames } = await mountFlow({}, server)
    frames.open()
    await openMenu()
    expect(item(TO_BUG).getAttribute('aria-disabled')).toBe('true')

    server.judgement = null
    const answered = async () => {
      frames.emit('qna_answer_registered', { project: 'p', docId: `${FLOW}.0002-T` })
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await settle(3)
    }
    await answered()
    expect(words(TO_BUG)).toBe('⇄ 버그로 전환')
    expect(item(TO_BUG).getAttribute('aria-disabled')).toBe('false')

    await closeWithEscape()
    const reads = server.documentReads(ROOT_R).length
    await answered()
    expect(server.documentReads(ROOT_R)).toHaveLength(reads)
  })

  it('is locked in a past revision view, as the badge is', async () => {
    const { openMenu } = await mountFlow({ viewRevisionNo: 1 })
    await openMenu()
    expect(words(TO_BUG)).toBe('⇄ 버그로 전환 — 지난 리비전이라 바꿀 수 없습니다.')
    expect(item(TO_BUG).getAttribute('aria-disabled')).toBe('true')
  })

  it('is absent on another card, in the multi-selection menu and on a root that is not the start card', async () => {
    const server = kindSwitchServer()
    const { openMenu, center } = await mountFlow({}, server)
    await openMenu('gn_work')
    expect(keys()).toContain('node.run.holdSet')
    expect(keys().filter((key) => key?.startsWith('node.run.switch'))).toEqual([])
    await closeWithEscape()

    center.setSelectMode(true)
    center.selectNodes(FLOW, ['gn_start', 'gn_work'])
    await settle(2)
    await openMenu()
    expect(keys()).toContain('multi.copy')
    expect(keys().filter((key) => key?.includes('switch'))).toEqual([])
    await closeWithEscape()

    center.setSelectMode(false)
    center.selectNode(FLOW, 'gn_start')
    await settle(2)
    server.judgement = judgedRefusal('root_not_start_card')
    await openMenu()
    expect(keys()).toContain('node.detail')
    expect(keys()).not.toContain(TO_BUG)
  })

  it('switches once at a click with no confirmation, then reads the Canvas again', async () => {
    const { openMenu, center, server, graphReads } = await mountFlow()
    const before = graphReads()
    await openMenu()
    item(TO_BUG).click()
    await settle(6)
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(menuEl()).toBeNull()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(graphReads()).toBe(before + 1)
    expect(graphOf(center, FLOW).nodes.find((node) => node.id === 'gn_start')?.document?.docId).toBe(ROOT_B)
  })

  it('has no switch when none is lent', async () => {
    const server = kindSwitchServer()
    const { w } = await mountHarness({ flows: [FLOW], server: true, source: { loadGraph: async () => confirmedFlow(server) } })
    rightClick(card(w, 'gn_start'))
    await settle(3)
    expect(keys()).toContain('node.run.holdSet')
    expect(keys()).not.toContain(TO_BUG)
  })
})

describe('flowCardMenu with a kind switch', () => {
  const input: FlowCardMenuInput = {
    nodeStatus: 'done', hold: false, stored: true, lock: null, run: { status: 'idle' }, known: true, ownership: 'graph', busy: false,
    canHold: true, canTimeMachine: true, canDiscard: true, kindSwitch: { to: 'B', reasonKey: null },
  }
  const menuKeys = (over: Partial<FlowCardMenuInput>) => flowCardMenu({ ...input, ...over }).map((entry) => entry.key)

  it('comes first, whatever the other items are', () => {
    expect(menuKeys({})).toEqual(['switch_to_bug', 'hold_set', 'time_machine', 'discard'])
    expect(menuKeys({ kindSwitch: { to: 'R', reasonKey: null }, stored: false, nodeStatus: null })).toEqual(['switch_to_requirement'])
    expect(menuKeys({ discarded: true })).toEqual(['switch_to_bug', 'discard_cancel', 'delete'])
    expect(menuKeys({ kindSwitch: null })).toEqual(['hold_set', 'time_machine', 'discard'])
  })

  it('waits with the reason it is given', () => {
    expect(flowCardMenu({ ...input, kindSwitch: { to: 'B', reasonKey: 'some.reason' } })[0])
      .toEqual({ key: 'switch_to_bug', disabled: true, reason: null, reasonKey: 'some.reason', danger: false })
  })
})
