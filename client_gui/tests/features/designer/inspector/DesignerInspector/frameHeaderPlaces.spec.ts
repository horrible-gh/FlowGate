import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import { registrationViolations } from '@/features/designer/inspector/inspectorRegistry'
import { mountApp } from '@testkit/mount/mountApp'
import { mountFrame } from '@testkit/seed/features/designer/inspector/inspectorFrame'
import {
  fixtureRegistry,
  probePart,
  registration,
  registrationModules,
  SELECTIONS,
  selectionOf,
  UNASSIGNED_GRAPH,
  UNASSIGNED_REQ_NODE,
} from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

/** A menu probe: one item that says whether it was given `close`. */
const menuProbe = defineComponent({
  props: { target: { type: Object, required: true }, close: { type: Function, required: false } },
  setup: (props) => () => h('button', { type: 'button', role: 'menuitem', 'data-test': 'probe-menu', 'data-close': typeof props.close === 'function' ? 'yes' : 'no' }, 'probe'),
})

const docsTab = registration({ key: 'docs', order: 4, tab: { key: 'documents', component: probePart('documents') } })

async function openMenu(wrapper: Awaited<ReturnType<typeof mountFrame>>['wrapper']) {
  await wrapper.get('[data-test="designer-inspector-more"]').trigger('click')
  await settle()
  return [...document.body.querySelectorAll<HTMLElement>('.ui-dropdown-menu [role="menuitem"]')]
}

describe('registry contract for the header places', () => {
  it('accepts a registration that contributes only a kind badge or only menu items', () => {
    const modules = registrationModules([
      registration({ key: 'kind', order: 1, requiresDocument: false, headerKind: probePart('kind') }),
      registration({ key: 'menu', order: 2, requiresDocument: false, headerMenu: menuProbe }),
    ])
    expect(registrationViolations(modules)).toEqual([])
  })

  it('names every place when a registration contributes nothing', () => {
    expect(registrationViolations(registrationModules([registration({ key: 'none', order: 1 })]))).toEqual([
      'features/none: contributes no tab, header action, header meta, header kind, header menu or header memo',
    ])
  })
})

describe('the frame lays out the kind badge and the menu items', () => {
  const registry = fixtureRegistry([
    registration({ key: 'kind', order: 1, requiresDocument: false, headerKind: probePart('kind') }),
    registration({ key: 'kindToo', order: 2, requiresDocument: false, headerKind: probePart('kindToo') }),
    registration({ key: 'menu', order: 3, requiresDocument: false, headerMenu: menuProbe }),
    docsTab,
  ])

  it('lets the first applying kind replace the static badge and puts menu items after the copy-id item, given close', async () => {
    const { wrapper } = await mountFrame(SELECTIONS.sequence, { registry })
    const header = wrapper.get('[data-test="designer-inspector-header"]')
    expect(header.find('[data-test="probe-kind"]').exists()).toBe(true)
    expect(header.find('[data-test="probe-kindToo"]').exists()).toBe(false)
    expect(header.find('[data-test="designer-inspector-kind"]').exists()).toBe(false)
    const items = await openMenu(wrapper)
    expect(items.map((item) => item.getAttribute('data-test'))).toEqual(['designer-inspector-copy-id', 'probe-menu'])
    expect(items[1].getAttribute('data-close')).toBe('yes')
  })

  it('keeps the default pill on other cards when a header state predicate applies only to gates', async () => {
    const gateState = fixtureRegistry([
      registration({ key: 'gateState', order: 1, requiresDocument: false, headerState: probePart('gate-state'), headerStateApplies: (target) => target.nodeType === 'gate' }),
    ])
    const { wrapper } = await mountFrame(SELECTIONS.graph, { registry: gateState })
    expect(wrapper.find('[data-test="designer-inspector-pill"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="probe-gate-state"]').exists()).toBe(false)
    await wrapper.setProps({ selection: SELECTIONS.graphGate })
    await settle()
    expect(wrapper.find('[data-test="probe-gate-state"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-inspector-pill"]').exists()).toBe(false)
  })

  it('keeps the static badge without a header kind', async () => {
    const { wrapper } = await mountFrame(SELECTIONS.sequence, { registry: fixtureRegistry([docsTab]) })
    expect(wrapper.get('[data-test="designer-inspector-kind"]').text()).toBe('작업')
  })
})

describe('the header line', () => {
  const none = fixtureRegistry([])
  const bugNode = { ...UNASSIGNED_REQ_NODE, id: 'doc:b', docType: 'B', document: { ...UNASSIGNED_REQ_NODE.document!, docId: 'flowgate.v02.0050.0001-B', typeCode: 'B' } }
  const bugSelection = selectionOf({ ...UNASSIGNED_GRAPH, nodes: [bugNode] }, bugNode.id)

  // One label (the Canvas state) in its tone; server states that say the same are not repeated, the raw values stay in hidden spans and the tooltip.
  it('puts the states in one pill that takes the Canvas state tone and says each thing once', async () => {
    const { wrapper } = await mountFrame(SELECTIONS.graph, { registry: none })
    const pill = wrapper.get('[data-test="designer-inspector-pill"]')
    expect(pill.classes()).toContain('inspector-header-pill--success')
    expect(pill.get('[data-test="designer-inspector-pill-label"]').text()).toBe('완료')
    expect(pill.find('[data-test="designer-inspector-pill-sub"]').exists()).toBe(false)
    expect(pill.get('[data-test="designer-inspector-doc-status"]').attributes('data-value')).toBe('approved')
    expect(pill.get('[data-test="designer-inspector-run-status"]').attributes('data-value')).toBe('completed')
    expect(pill.get('[data-test="designer-inspector-state"]').attributes('data-value')).toBe('done')
    expect(pill.attributes('title')).toBe('문서 상태: 승인됨 (approved) / 실행 상태: 완료 (completed)')
  })

  it('draws no pill for a Node with no state, and neither a pill nor a state icon for an unreached draft gate', async () => {
    const node = { ...UNASSIGNED_REQ_NODE, id: 'gn_bare', state: null, document: null }
    const bare = await mountFrame(selectionOf({ ...UNASSIGNED_GRAPH, nodes: [node] }, node.id), { registry: none })
    expect(bare.wrapper.find('[data-test="designer-inspector-pill"]').exists()).toBe(false)
    const gate = await mountFrame(SELECTIONS.graphGate)
    expect(gate.wrapper.find('[data-test="designer-inspector-pill-label"]').exists()).toBe(false)
    expect(gate.wrapper.find('[data-test="gate-header-state"]').exists()).toBe(false)
    expect(gate.wrapper.find('[data-test="designer-inspector-pill-sub"]').exists()).toBe(false)
  })

  it('shows a bug root with the bug name and the red accent', async () => {
    const { wrapper } = await mountFrame(bugSelection, { registry: none })
    expect(wrapper.get('[data-test="designer-inspector-kind"]').text()).toBe('버그')
    expect((wrapper.get('[data-test="designer-inspector-header"]').element as HTMLElement).style.getPropertyValue('--inspector-kind-accent')).toBe('#ef4444')
  })

  it('names the bug root Bug in English', async () => {
    answerReadsNotFound()
    const frames = projectEventFrames()
    const { wrapper } = await mountApp(DesignerInspector, { props: { selection: bugSelection, registry: none }, locale: 'en' })
    frames.open()
    await settle()
    expect(wrapper.get('[data-test="designer-inspector-kind"]').text()).toBe('Bug')
  })
})
