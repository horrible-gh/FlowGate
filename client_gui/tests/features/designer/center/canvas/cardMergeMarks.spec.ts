import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

const t = (key: string, params: Record<string, unknown> = {}) => i18n.global.t(key, params)

const render = (data: Record<string, unknown>) =>
  mountApp(FlowNodeCard, {
    props: { id: 'gn_2', data: { kind: 'task', title: 'Card', selected: false, state: null, ...data } },
    stubs: commonStubs,
  }).then(({ wrapper }) => wrapper)

describe('where the merge of a card result shows on the Canvas card', () => {
  it('draws a waiting merge as an hourglass that names the card it waits for, in the head row only', async () => {
    const w = await render({ integration: 'pending', integrationBlockedTitle: '업로드 대기열 이전', integrationBlockedConflict: true })
    const mark = w.get('.flow-node-head [data-test="designer-canvas-node-integration"]')
    expect(mark.attributes('title')).toBe(t('gui.designer.center.integration.waiting_for', { title: '업로드 대기열 이전' }))
    expect(mark.attributes('title')).toBe('‘업로드 대기열 이전’ 카드 충돌 해결을 기다리는 중')
    // Behind a card that is merging (not conflicting) it says so.
    const merging = await render({ integration: 'pending', integrationBlockedTitle: '작업C' })
    expect(merging.get('[data-test="designer-canvas-node-integration"]').attributes('title')).toBe('‘작업C’ 카드의 병합이 끝나기를 기다리는 중')
    expect(w.findAll('.flow-node-footer button')).toHaveLength(0)
    expect(w.findAll('.flow-node-card > *').map((el) => el.classes()[0])).not.toContain('flow-node-below')
  })

  it('says it waits for its turn when no card is named', async () => {
    const w = await render({ integration: 'pending' })
    expect(w.get('[data-test="designer-canvas-node-integration"]').attributes('title')).toBe(t('gui.designer.center.integration.waiting_turn'))
  })

  it('keeps the conflict button in its footer place and names the card tab', async () => {
    const w = await render({ integration: 'conflict' })
    const button = w.get('.flow-node-footer [data-test="designer-canvas-node-conflict"]')
    expect(button.attributes('title')).toBe(`${t('gui.designer.center.integration.conflict')} · ${t('gui.designer.center.integration.open_conflict')}`)
    await button.trigger('click')
    expect(w.emitted('conflict')).toEqual([['gn_2']])
  })

  it('carries the title of the blocking card for a waiting merge only', () => {
    const graph = {
      flowId: 'f', edges: [],
      nodes: [
        { id: 'gn_4', kind: 'task', title: '업로드 대기열 이전', x: 0, y: 0, nodeRun: { status: 'review', openedAt: null, finishedAt: null, resultDocId: null, integrationStatus: 'conflict', integrationReason: 'merge_session:31' } },
        { id: 'gn_2', kind: 'task', title: '승인 화면', x: 200, y: 0, nodeRun: { status: 'review', openedAt: null, finishedAt: null, resultDocId: null, integrationStatus: 'pending', integrationReason: 'session_busy', integrationBlockedBy: 'gn_4' } },
      ],
    } as unknown as FlowGraph
    const [conflict, waiting] = toVueFlowNodes(graph, null)
    expect(waiting.data!.integration).toBe('pending')
    expect(waiting.data!.integrationBlockedTitle).toBe('업로드 대기열 이전')
    expect(waiting.data!.integrationBlockedConflict).toBe(true)
    expect(conflict.data!.integrationBlockedTitle).toBeUndefined()
  })
})
