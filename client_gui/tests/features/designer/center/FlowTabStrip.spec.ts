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
})
