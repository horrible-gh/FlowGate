import { describe, expect, it } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import type { FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'
import { closeMergeWindow, mergeWindows, openMergeWindow } from '@/features/designer/inspector/features/merge/mergeWindows'
import { contributionsFor, inspectorRegistry, registrationViolations } from '@/features/designer/inspector/inspectorRegistry'
import { mountApp } from '@testkit/mount/mountApp'
import { activeTabLabel, byTest, clickTab, mountOnRegistry, sectionKeys, tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { joinSelection, mergeFrameRegistry, mergeOpenRequests, mergeQ, mergeSelection, mountMergeHost } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeDone } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { installInspectorFeatureMessages, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const DONE: Partial<FlowGraphNodeRun> = { status: 'done', integrationStatus: 'integrated' }

/** Mount the Frame with every real feature on a join card whose merge state read answers `reply`. */
async function mountJoin(run: Partial<FlowGraphNodeRun> | null, reply: Record<string, unknown> = {}) {
  const card = mergeCard()
  answerReadsNotFound()
  mergeServer(card, [mergeReply(reply)])
  installInspectorFeatureMessages()
  const wrapper = await mountOnRegistry({ selection: joinSelection(card, run) }, inspectorRegistry)
  await settle(2)
  return { card, wrapper }
}

describe('the Inspector header of a join card', () => {
  it('shows the glyph, color and name of the Canvas card, and no title that only repeats the name', async () => {
    const { wrapper } = await mountJoin(null)
    const canvas = (await mountApp(FlowNodeCard, {
      props: { id: 'j', data: { kind: 'join', title: '합류', state: 'draft', selected: false, join: true } }, stubs: { Handle: true },
    })).wrapper
    const header = byTest(wrapper, 'designer-inspector-header')
    expect(header.attributes('data-kind')).toBe('join')
    expect(byTest(wrapper, 'designer-inspector-kind').text()).toBe('합류')
    expect(canvas.get('[data-test="designer-canvas-node-kind"]').text()).toBe('합류')
    expect(wrapper.get('.inspector-header-icon path').attributes('d')).toBe(canvas.get('.flow-node-icon path').attributes('d'))
    const accent = (header.element as HTMLElement).style.getPropertyValue('--inspector-kind-accent')
    expect(accent).toBe('#2dd4bf')
    expect((canvas.get('[data-test="designer-canvas-node"]').element as HTMLElement).style.getPropertyValue('--flow-node-accent')).toBe(accent)
    expect(wrapper.find('[data-test="designer-inspector-title"]').exists()).toBe(false)
  })

  it('has no memo button, while a task card keeps its own', async () => {
    const { card, wrapper } = await mountJoin(null)
    expect(wrapper.find('[data-test="designer-inspector-memo"]').exists()).toBe(false)
    await wrapper.setProps({ selection: mergeSelection(card, null, 'task') })
    expect(wrapper.find('[data-test="designer-inspector-memo"]').exists()).toBe(true)
  })

  it.each([
    [{ integrationStatus: 'pending' }, '병합 대기', 'info'],
    [{ integrationStatus: 'integrating' }, '병합 중', 'info'],
    [{ integrationStatus: 'conflict' }, '병합 충돌', 'danger'],
    [{ integrationStatus: 'failed' }, '병합 실패', 'danger'],
    [DONE, '완료', 'success'],
  ] as [Partial<FlowGraphNodeRun>, string, string][])('names the merge state of %o in the pill', async (run, label, tone) => {
    const { wrapper } = await mountJoin(run, run === DONE ? mergeDone() : {})
    expect(byTest(wrapper, 'designer-inspector-pill-label').text()).toBe(label)
    expect(byTest(wrapper, 'designer-inspector-pill').attributes('data-tone')).toBe(tone)
    expect(wrapper.find('[data-test="designer-inspector-pill-sub"]').exists()).toBe(false)
  })

  it('keeps the card state of a task card whose result is merging', async () => {
    const { card, wrapper } = await mountJoin(null)
    await wrapper.setProps({ selection: mergeSelection(card, { status: 'open', integrationStatus: 'conflict' }) })
    expect(byTest(wrapper, 'designer-inspector-pill-label').text()).not.toBe('병합 충돌')
  })
})

describe('the Inspector body of a join card', () => {
  it('takes the merge and reflection features alone from the real registry', () => {
    const target = targetOf(joinSelection(mergeCard(), null))
    expect(contributionsFor(inspectorRegistry, target).map((entry) => entry.key)).toEqual(['merge', 'joinReflection'])
    const entry = { key: 'a', order: 1, requiresDocument: false, joinCard: 'yes', messages: { ko: {}, en: {}, ja: {} }, tab: { key: 'documents', component: {} } }
    expect(registrationViolations({ './features/a/register.ts': { default: entry } })).toEqual(['features/a: joinCard is not a boolean'])
  })

  it('has no tab strip and no merge row while there is nothing to merge, only its reflection line', async () => {
    const { wrapper } = await mountJoin(null)
    expect(wrapper.find('[data-test="designer-inspector-tabs"]').exists()).toBe(false)
    const body = byTest(wrapper, 'designer-inspector-body')
    expect(body.attributes('role')).toBeUndefined()
    expect(sectionKeys(wrapper)).toEqual(['joinReflection'])
    expect(body.findAll('[data-test="inspector-slot-name"]').map((name) => name.text())).toEqual(['반영결과'])
  })

  it.each([['pending', '대기'], ['integrating', '진행 중'], ['conflict', '충돌'], ['failed', '실패']])('shows the %s merge row above the reflection line, which opens the merge window', async (integrationStatus, label) => {
    const { card, wrapper } = await mountJoin({ integrationStatus })
    const requests = mergeOpenRequests()
    expect(sectionKeys(wrapper)).toEqual(['merge', 'joinReflection'])
    expect(mergeQ(wrapper, 'merge-row').get('[data-test="inspector-slot-state"]').text()).toBe(label)
    await mergeQ(wrapper, 'merge-open').trigger('click')
    expect(requests).toEqual([{ flowId: card.flow, nodeKey: card.node }])
  })

  it('keeps a done row without a button after a merge without a conflict', async () => {
    const { wrapper } = await mountJoin(DONE, mergeDone())
    const row = mergeQ(wrapper, 'merge-row')
    expect(row.get('[data-test="inspector-slot-state"]').text()).toBe('완료')
    expect(row.get('[data-test="inspector-slot-state"]').attributes('data-tone')).toBe('success')
    expect(row.findAll('button')).toHaveLength(0)
  })

  it('keeps the button of a done row whose conflict an AI resolved', async () => {
    const autoResolve = { state: 'succeeded', attempt: 1, max_attempts: 3, attempts: [], unresolved: [] }
    const { wrapper } = await mountJoin(DONE, mergeDone({ auto_resolve: autoResolve }))
    await waitUntil(() => mergeQ(wrapper, 'merge-open').exists())
    expect(mergeQ(wrapper, 'merge-row').get('[data-test="inspector-slot-state"]').text()).toBe('완료')
  })

  it('reads as done once the closed window saw the merge end, before the Canvas run says so', async () => {
    const { card, wrapper } = await mountJoin({ integrationStatus: 'conflict' }, mergeDone())
    await mountMergeHost()
    const target = targetOf(joinSelection(card, { integrationStatus: 'conflict' }))
    openMergeWindow(() => target)
    await waitUntil(() => document.querySelector('[data-test="merge-window"]')?.getAttribute('data-screen') === 'merged')
    closeMergeWindow(mergeWindows[0]!.key)
    await settle()
    const state = mergeQ(wrapper, 'merge-row').get('[data-test="inspector-slot-state"]')
    expect([state.text(), state.attributes('data-tone')]).toEqual(['완료', 'success'])
    expect(mergeQ(wrapper, 'merge-open').exists()).toBe(false)
  })

  it('keeps the tab picked on another card while a join card is passed over', async () => {
    const card = mergeCard()
    answerReadsNotFound()
    mergeServer(card, [mergeReply()])
    installInspectorFeatureMessages()
    const task = mergeSelection(card, null, 'task')
    const wrapper = await mountOnRegistry({ selection: task }, mergeFrameRegistry())
    const tabs = tabLabels(wrapper)
    await clickTab(wrapper, 'Q&A')
    await wrapper.setProps({ selection: joinSelection(card, null) })
    expect(tabLabels(wrapper)).toEqual([])
    await wrapper.setProps({ selection: task })
    expect(tabLabels(wrapper)).toEqual(tabs)
    expect(activeTabLabel(wrapper)).toBe('Q&A')
  })
})
