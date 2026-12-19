import { defineComponent, h, inject, onBeforeUnmount, onMounted } from 'vue'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { INSPECTOR_HOST, type InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { fixtureRegistry, probePart, registration, SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { byTest, clickTab, mountOnRegistry } from '@testkit/seed/features/designer/inspector/frameFixtures'

describe('DesignerInspector registry', () => {
  // A feature's windows host lives with the Frame: no selection, another Node or an unselected Designer never unmounts it.
  it('draws every windows host whatever is selected and gives it the selection or null', async () => {
    let mounted = 0
    let unmounted = 0
    const Host = defineComponent({
      props: { target: { type: Object, default: null } },
      setup(props) {
        onMounted(() => mounted++)
        onBeforeUnmount(() => unmounted++)
        return () => h('div', { 'data-test': 'probe-windows', 'data-doc': (props.target as InspectorTarget | null)?.docId ?? 'none' })
      },
    })
    const registry = fixtureRegistry([
      registration({ key: 'documents', order: 500, tab: { key: 'documents', component: probePart('documents') } }),
      registration({ key: 'researchWindows', order: 580, cardKinds: ['research'], tab: { key: 'documents', component: probePart('research') }, windows: Host }),
    ])
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, registry)
    expect(w.find('[data-test="probe-research"]').exists()).toBe(false)
    expect(byTest(w, 'probe-windows').attributes('data-doc')).toBe('flowgate.v02.0048.0011-TR')
    await w.setProps({ selection: null })
    expect(byTest(w, 'designer-inspector').attributes('data-selected')).toBe('false')
    expect(byTest(w, 'probe-windows').attributes('data-doc')).toBe('none')
    await w.setProps({ selection: SELECTIONS.graphGate })
    expect(byTest(w, 'probe-windows').attributes('data-doc')).toBe('none')
    await w.setProps({ selection: SELECTIONS.sequence })
    await clickTab(w, '설정')
    expect(byTest(w, 'probe-windows').attributes('data-doc')).toBe('flowgate.v02.0048.0011-TR')
    await w.setProps({ unselected: true })
    expect(byTest(w, 'probe-windows').attributes('data-doc')).toBe('none')
    expect([mounted, unmounted]).toEqual([1, 0])
  })

  it('merges the registry strings so a feature part can use them', async () => {
    const Part = defineComponent({
      props: { target: { type: Object, required: true } },
      setup: () => () => h('p', { 'data-test': 'worded' }, i18n.global.t('gui.inspector.worded.title')),
    })
    const registry = fixtureRegistry([
      registration({ key: 'worded', order: 1, tab: { key: 'documents', component: Part }, messages: { ko: { title: '단어' }, en: { title: 'Word' }, ja: { title: '単語' } } }),
    ])
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, registry)
    expect(byTest(w, 'worded').text()).toBe('단어')
  })
})

function intentPart(intent: InspectorHostIntent) {
  return defineComponent({
    name: `Intent_${intent.kind}`,
    props: { target: { type: Object, required: true } },
    setup() {
      const host = inject(INSPECTOR_HOST)!
      return () => h('button', { 'data-test': `intent-${intent.kind}`, onClick: () => host.request(intent) }, intent.kind)
    },
  })
}

describe('DesignerInspector host intents', () => {
  it('leave the Frame as the host event', async () => {
    const registry = fixtureRegistry([registration({ key: 'go', order: 1, headerAction: intentPart({ kind: 'select-node', nodeId: 'x' }) })])
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, registry)
    await byTest(w, 'intent-select-node').trigger('click')
    expect(w.emitted('host')).toEqual([[{ kind: 'select-node', nodeId: 'x' }]])
  })
})
