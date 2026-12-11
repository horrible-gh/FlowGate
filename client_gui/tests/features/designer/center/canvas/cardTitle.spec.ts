import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import i18n from '@shared/i18n'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import type { FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'

const data: FlowGateNodeData = { kind: 'task', docType: 'T', title: '로그인 개선', state: 'draft', selected: false }

/** The card inside a host that counts what reaches it (the place of the Vue Flow node wrapper). */
async function mountCard(cardData: FlowGateNodeData) {
  const reached = { click: 0, pointerdown: 0 }
  const Host = defineComponent({
    props: { data: { type: Object, required: true } },
    setup: (props) => () =>
      h('div', { 'data-test': 'host', onClick: () => { reached.click += 1 }, onPointerdown: () => { reached.pointerdown += 1 } }, [
        h(FlowNodeCard, { id: 'n_1', data: props.data as FlowGateNodeData }),
      ]),
  })
  const { wrapper } = await mountApp(Host, { props: { data: cardData }, stubs: commonStubs })
  return { wrapper, reached }
}

const find = (w: { find: (selector: string) => any }, test: string) => w.find(`[data-test="designer-canvas-node-${test}"]`)

describe('FlowNodeCard shows the title only', () => {
  it('shows the title with its tooltip, no editor parts, and lets a click on it reach the card', async () => {
    const { wrapper: w, reached } = await mountCard(data)
    const title = find(w, 'title')
    expect(title.text()).toBe('로그인 개선')
    expect(title.attributes('title')).toBe('로그인 개선')
    expect(title.classes()).not.toContain('is-editable')
    for (const part of ['title-editor', 'title-input', 'title-save', 'title-cancel', 'title-edit', 'title-note']) {
      expect(find(w, part).exists(), part).toBe(false)
    }
    expect(w.findAll('input, textarea, [contenteditable]')).toHaveLength(0)
    await title.trigger('pointerdown')
    await title.trigger('click')
    expect(reached.pointerdown).toBe(1)
    expect(reached.click).toBe(1)
    expect(find(w, 'title-input').exists()).toBe(false)
  })

  it('opens nothing for an editable title state of old card data, because the card data has no edit fields', async () => {
    const { wrapper: w } = await mountCard({ ...data, titleEditable: true } as FlowGateNodeData)
    await find(w, 'title').trigger('click')
    expect(find(w, 'title-input').exists()).toBe(false)
    expect(find(w, 'title-edit').exists()).toBe(false)
  })

  it('does not show a title that repeats the kind name and puts no pen entry in its place', async () => {
    const { wrapper: w } = await mountCard({ ...data, title: '작업' })
    expect(find(w, 'title').exists()).toBe(false)
    expect(find(w, 'title-edit').exists()).toBe(false)
  })

  it.each(['ko', 'en', 'ja'] as const)('hides defaults from every language while switching the screen from %s', async (createdLocale) => {
    const title = i18n.global.t('gui.designer.center.node_kinds.task', {}, { locale: createdLocale })
    const { wrapper: w } = await mountCard({ ...data, title: ` ${title} ` })
    for (const locale of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = locale
      await settle()
      expect(find(w, 'title').exists()).toBe(false)
      await w.setProps({ data: { ...data, title: '사용자 제목' } })
      expect(find(w, 'title').text()).toBe('사용자 제목')
      await w.setProps({ data: { ...data, title: ` ${title} ` } })
    }
  })

  it('still shows the approve button in the footer and the integration mark in the head', async () => {
    const gateState = { key: 'waiting_confirm', labelKey: 'gui.designer.center.card_states.waiting_confirm', tone: 'warning', reason: null }
    const { wrapper: approval } = await mountCard({ ...data, kind: 'approval', gateState, approvable: true } as FlowGateNodeData)
    expect(approval.find('.flow-node-footer [data-test="designer-canvas-node-approve"]').exists()).toBe(true)
    const { wrapper: pending } = await mountCard({ ...data, integration: 'pending' })
    expect(pending.find('.flow-node-head [data-test="designer-canvas-node-integration"]').exists()).toBe(true)
  })
})
