import { describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import SubflowCardDialog from '@/features/designer/center/SubflowCardDialog.vue'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { flowNodeKindDisplay } from '@/features/palette/flowNodeKinds'
import { mountApp } from '@testkit/mount/mountApp'
import { SUBFLOW_KEY, innerGraph, mainGraph } from '@testkit/seed/features/designer/center/subflowFlow'

const dataOf = (graph: ReturnType<typeof mainGraph>, id: string) => toVueFlowNodes(graph, null).find((node) => node.id === id)!.data

async function mountCard(graph: ReturnType<typeof mainGraph>, id: string, locale = 'ko') {
  const { wrapper } = await mountApp(FlowNodeCard, { props: { id, data: dataOf(graph, id) }, stubs: { Handle: true }, locale })
  return wrapper
}

const STATE = '[data-test="designer-canvas-node-subflow-state"]'
const OPEN_MAIN = 'designer-canvas-node-open-main'

describe('subflow card', () => {
  it('shows its name, progress and open button, and opens on the button', async () => {
    const w = await mountCard(mainGraph({ cards: 4, done: 1, state: 'running' }), SUBFLOW_KEY)
    const card = w.get('[data-test="designer-canvas-node"]')
    expect(card.classes()).toEqual(expect.arrayContaining(['is-subflow', 'is-subflow-kind']))
    expect(w.get('[data-test="designer-canvas-node-kind"]').text()).toBe('서브플로우')
    expect(w.get('[data-test="designer-canvas-node-progress"]').text()).toBe('1/4')
    expect(w.get('[data-test="designer-canvas-node-progress"] i').attributes('style')).toContain('25%')
    const open = w.get('[data-test="designer-canvas-node-open-subflow"]')
    expect(open.attributes('aria-label')).toBe('열기')
    await open.trigger('click')
    expect(w.emitted('open-subflow')).toEqual([[SUBFLOW_KEY]])
  })

  it.each([
    ['running', '진행 중'], ['merging', '합류 중'], ['intervention', '개입 필요'], ['conflict', '충돌'], ['done', '완료'],
  ])('%s is an icon named on hover, without a text of its own', async (state, name) => {
    const w = await mountCard(mainGraph({ cards: 2, done: 1, state }), SUBFLOW_KEY)
    expect(w.get(STATE).attributes('title')).toBe(name)
    expect(w.text()).not.toContain(name)
    expect(w.find('[data-test="designer-canvas-node-conflict"]').exists()).toBe(state === 'conflict')
  })

  it('keeps the common frame and has no mark while nothing is inside', async () => {
    const w = await mountCard(mainGraph({ cards: 0, done: 0, state: 'waiting' }), SUBFLOW_KEY)
    expect(w.get('[data-test="designer-canvas-node"]').classes()).not.toContain('is-empty-subflow')
    expect(w.get('[data-test="designer-canvas-node-progress"]').text()).toBe('0/0')
    expect(w.find(STATE).exists()).toBe(false)
  })
})

describe('subflow rename window', () => {
  const dialog = { kind: 'rename', flowId: 'f1', nodeKey: SUBFLOW_KEY, count: 0, title: 'Payment' }
  const one = (name: string) => document.body.querySelector<HTMLElement>(`[data-test="${name}"]`)!

  it.each([
    ['ko', '서브플로우 이름 변경', '이름 변경'], ['en', 'Rename subflow', 'Rename'], ['ja', 'サブフロー名を変更', '名前を変更'],
  ])('%s shows its title and rename button, with the name focused', async (locale, title, button) => {
    const { wrapper } = await mountApp(SubflowCardDialog, { props: { dialog }, locale: locale as 'ko' })
    await nextTick()
    expect(one('subflow-dialog-title').textContent).toBe(title)
    expect(one('subflow-dialog-save').textContent!.trim()).toBe(button)
    expect(document.activeElement).toBe(one('subflow-dialog-name'))
    one('subflow-dialog-close').click()
    expect(wrapper.emitted('close')).toHaveLength(1)
    one('subflow-dialog-save').click()
    expect(wrapper.emitted('confirm')).toEqual([['Payment']])
  })
})

describe('start and end cards', () => {
  it.each([['gn_in', '시작', 'Start', '開始'], ['gn_out', '종료', 'End', '終了']])(
    '%s is the common card with the subflow name, no number, no document button and the way back to the main Canvas', async (id, ko, en, ja) => {
      for (const [locale, name, back] of [['ko', ko, '메인으로'], ['en', en, 'Back to main'], ['ja', ja, 'メインに戻る']] as const) {
        const w = await mountCard(innerGraph(), id, locale)
        expect(w.get('[data-test="designer-canvas-node-kind"]').text()).toBe(name)
        expect(w.text()).toContain('Payment')
        expect(w.text()).not.toMatch(/#\d/)
        expect(w.get('[data-test="designer-canvas-node"]').classes()).toContain('is-subflow-kind')
        expect(w.get('[data-test="designer-canvas-node"]').classes()).not.toContain('is-unknown')
        expect(w.findAll('[data-test="designer-canvas-node-document"]')).toHaveLength(0)
        const buttons = w.findAll('button')
        expect(buttons.map((button) => button.attributes('data-test'))).toEqual([OPEN_MAIN])
        expect([buttons[0]!.attributes('title'), buttons[0]!.attributes('aria-label')]).toEqual([back, back])
        expect(buttons[0]!.classes()).toEqual(['flow-node-document', 'nodrag', 'nopan'])
        expect(w.text()).not.toContain(back)
        await buttons[0]!.trigger('click')
        expect(w.emitted('open-main')).toEqual([[]])
      }
    },
  )

  it('no other card has the way back', async () => {
    for (const [graph, id] of [[innerGraph(), 'gn_b'], [mainGraph(), 'gn_a'], [mainGraph(), SUBFLOW_KEY]] as const) {
      expect((await mountCard(graph, id)).find(`[data-test="${OPEN_MAIN}"]`).exists(), id).toBe(false)
    }
  })

  it('an end card in conflict has the way back on the left and the conflict button on the right', async () => {
    const graph = innerGraph()
    const nodeRun = { status: 'done', openedAt: null, finishedAt: null, resultDocId: null, integrationStatus: 'conflict' }
    const w = await mountCard({ ...graph, nodes: graph.nodes.map((node) => (node.id === 'gn_out' ? { ...node, nodeRun } : node)) } as typeof graph, 'gn_out')
    const footer = w.get('[data-test="designer-canvas-node-footer"]')
    expect(footer.findAll('button').map((button) => button.attributes('data-test'))).toEqual([OPEN_MAIN, 'designer-canvas-node-conflict'])
    expect(footer.get('.flow-node-documents').findAll('button').map((button) => button.attributes('data-test'))).toEqual([OPEN_MAIN])
    await footer.get('[data-test="designer-canvas-node-conflict"]').trigger('click')
    expect(w.emitted('conflict')).toEqual([['gn_out']])
    expect(w.emitted('open-main')).toBeUndefined()
  })

  it('the three kinds share one color and are known kinds', () => {
    for (const kind of ['subflow', 'subflow_start', 'subflow_end']) {
      expect(flowNodeKindDisplay(kind).key).toBe(kind)
      expect(flowNodeKindDisplay(kind).accent).toBe('#b5d143')
    }
  })
})
