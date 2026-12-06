/** F91-18: the Flow run / chat marks stand alone (no Designer code) and the tab draws them. */
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import FlowRunMark from '@/components/flow/FlowRunMark.vue'
import FlowChatMark from '@/components/flow/FlowChatMark.vue'
import FlowTabStrip from '@/features/designer/center/FlowTabStrip.vue'

registerAppMessages(i18n)
const SRC = resolve(__dirname, '../../../src/components/flow')
const importsOf = (src: string) => [...src.matchAll(/^\s*import\s[^'"]*['"]([^'"]+)['"]/gm)].map((m) => m[1])

describe('FlowRunMark / FlowChatMark', () => {
  it.each(['running', 'paused', 'stopping'] as const)('run mark %s', (state) => {
    i18n.global.locale.value = 'ko'
    const w = mount(FlowRunMark, { props: { state }, global: { plugins: [i18n] } })
    const label = i18n.global.t(`gui.designer.center.tab_run.${state}`)
    expect(label).not.toContain('gui.')
    expect(w.classes()).toEqual(['flow-run-mark', `is-${state}`])
    expect(w.attributes('role')).toBe('img')
    expect(w.attributes('aria-label')).toBe(label)
    expect(w.attributes('title')).toBe(label)
    w.unmount()
  })

  it('drops only the title with tooltip=false', () => {
    const run = mount(FlowRunMark, { props: { state: 'running', tooltip: false }, global: { plugins: [i18n] } })
    expect(run.attributes('title')).toBeUndefined()
    expect(run.attributes('aria-label')).toBeTruthy()
    const chat = mount(FlowChatMark, { props: { tooltip: false }, global: { plugins: [i18n] } })
    expect(chat.attributes('title')).toBeUndefined()
    expect(chat.attributes('aria-label')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
  })

  it('chat mark is the 14px bubble', () => {
    const w = mount(FlowChatMark, { global: { plugins: [i18n] } })
    expect(w.classes()).toContain('flow-chat-mark')
    expect(w.attributes('title')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
    expect(w.get('svg.chat-bubble-icon').attributes('width')).toBe('14')
  })

  it('imports no Designer code', () => {
    for (const name of ['FlowRunMark.vue', 'FlowChatMark.vue']) {
      for (const spec of importsOf(readFileSync(resolve(SRC, name), 'utf8'))) {
        expect(spec, name).toMatch(/^(vue|vue-i18n|\.\.\/ui\/[A-Za-z]+\.vue)$/)
      }
    }
  })

  it('the tab keeps its run / chat attributes on the shared marks', () => {
    i18n.global.locale.value = 'ko'
    const w = mount(FlowTabStrip, {
      props: { tabs: [{ flowId: 'a', name: 'A' }], activeFlowId: 'a', runStates: { a: 'paused' }, chatStates: { a: true } },
      global: { plugins: [i18n] },
    })
    const run = w.get('[data-test="designer-flow-tab-run"]')
    expect(run.classes()).toEqual(expect.arrayContaining(['flow-tab-run', 'flow-run-mark', 'is-paused']))
    expect(run.attributes('data-run-status')).toBe('paused')
    expect(run.attributes('title')).toBe(i18n.global.t('gui.designer.center.tab_run.paused'))
    const chat = w.get('[data-test="designer-flow-tab-chat"]')
    expect(chat.classes()).toEqual(expect.arrayContaining(['flow-tab-chat', 'flow-chat-mark']))
    expect(chat.attributes('role')).toBe('img')
    w.unmount()
  })
})
