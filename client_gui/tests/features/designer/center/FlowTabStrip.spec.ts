import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import FlowTabStrip from '@/features/designer/center/FlowTabStrip.vue'

const tabs = [
  { flowId: 'flowgate.v02test.0074', name: '파일첨부 리뉴얼' },
  { flowId: 'flowgate.v02test.0076', name: '선' },
  { flowId: 'local-draft', name: '새 플로우' },
]

const mountStrip = () =>
  mountApp(FlowTabStrip, {
    props: { tabs, activeFlowId: 'flowgate.v02test.0074', chatStates: { 'flowgate.v02test.0076': true } },
  }).then(({ wrapper }) => wrapper)
const button = (w: VueWrapper, id: string) => w.get(`[data-test="designer-flow-tab"][data-flow-id="${id}"] [data-test="designer-flow-tab-button"]`)

describe('the Flow tab', () => {
  it('shows the Flow number before the name after the marks, with its hover, and keeps the close button', async () => {
    const w = await mountStrip()
    const first = button(w, 'flowgate.v02test.0074')
    expect(first.get('[data-test="designer-flow-tab-no"]').text()).toBe('F74')
    expect(first.text()).toMatch(/^F74\s*파일첨부 리뉴얼$/)
    expect(first.attributes('title')).toBe('F74 · 파일첨부 리뉴얼')
    const second = button(w, 'flowgate.v02test.0076')
    const kids = [...second.element.children].map((el) => el.getAttribute('data-test'))
    expect(kids).toEqual(['designer-flow-tab-chat', 'designer-flow-tab-no'])
    expect(second.get('[data-test="designer-flow-tab-no"]').text()).toBe('F76')
    expect(w.findAll('[data-test="designer-flow-tab"] .flow-tab-close')).toHaveLength(3)
  })

  it('shows the name alone for a Flow id without a group number', async () => {
    const w = await mountStrip()
    const local = button(w, 'local-draft')
    expect(local.find('[data-test="designer-flow-tab-no"]').exists()).toBe(false)
    expect(local.text()).toBe('새 플로우')
    expect(local.attributes('title')).toBe('새 플로우')
  })

  it('leads to the open subflow on the active tab alone, whose Flow name goes back to the main Canvas and takes cards', async () => {
    const w = await mountStrip()
    const path = () => w.findAll('[data-test="designer-flow-tab-subflow"]')
    const places = () => w.findAll('[data-subflow-drop]').map((el) => el.element)
    expect([path().length, places().length]).toEqual([0, 0])
    await button(w, 'flowgate.v02test.0074').trigger('click')
    expect(w.emitted('open-main')).toBeUndefined()

    const title = '아주 긴 이름을 가진 결제 화면 서브플로우'
    await w.setProps({ subflow: { title } })
    const [first, second] = [button(w, 'flowgate.v02test.0074'), button(w, 'flowgate.v02test.0076')]
    expect(path()).toHaveLength(1)
    expect(path()[0]!.element.previousElementSibling).toBe(first.element)
    expect([path()[0]!.text(), path()[0]!.attributes('title')]).toEqual([`›${title}`, title])
    expect(first.text()).toMatch(/^F74\s*파일첨부 리뉴얼$/)
    expect(places()).toEqual([first.element])
    expect(first.attributes('data-subflow-drop')).toBe('')

    await second.trigger('click')
    expect(w.emitted('activate')?.at(-1)).toEqual(['flowgate.v02test.0076'])
    expect(w.emitted('open-main')).toBeUndefined()
    await path()[0]!.trigger('click')
    expect(w.emitted('open-main')).toBeUndefined()
    await first.trigger('click')
    expect(w.emitted('open-main')).toEqual([['flowgate.v02test.0074']])
  })
})

describe('the project name on the Flow tabs', () => {
  const alpha = { flowId: 'p.ui.0001', name: 'Designer', projectId: 'p' }
  const alphaToo = { flowId: 'p.ui.0002', name: 'Canvas', projectId: 'p' }
  const beta = { flowId: 'q.m.0003', name: 'Beta Flow', projectId: 'q' }
  const mountTabs = (open: readonly Record<string, string>[]) =>
    mountApp(FlowTabStrip, { props: { tabs: open, activeFlowId: alpha.flowId } }).then(({ wrapper }) => wrapper)
  const projectNames = (w: VueWrapper) => w.findAll('[data-test="designer-flow-tab-project"]').map((el) => el.text())

  it('is on every tab, between the number and the name, while two projects are open under different numbers', async () => {
    const w = await mountTabs([alpha, alphaToo, beta])
    expect(projectNames(w)).toEqual(['p', 'p', 'q'])
    const kids = [...button(w, beta.flowId).element.children].map((el) => el.getAttribute('data-test'))
    expect(kids).toEqual(['designer-flow-tab-no', 'designer-flow-tab-project'])
    expect(button(w, beta.flowId).text()).toBe('F3qBeta Flow')
  })

  it('is on no tab while one project is open', async () => {
    expect(projectNames(await mountTabs([alpha, alphaToo]))).toEqual([])
  })

  it('leaves every tab when the last tab of the other project closes', async () => {
    const w = await mountTabs([alpha, alphaToo, beta])
    expect(projectNames(w)).toHaveLength(3)
    await w.setProps({ tabs: [alpha, alphaToo] })
    expect(projectNames(w)).toEqual([])
  })

  it('is not on a tab without a project', async () => {
    const w = await mountTabs([alpha, beta, { flowId: 'local-draft', name: 'Draft' }])
    expect(projectNames(w)).toEqual(['p', 'q'])
    expect(button(w, 'local-draft').text()).toBe('Draft')
  })
})
