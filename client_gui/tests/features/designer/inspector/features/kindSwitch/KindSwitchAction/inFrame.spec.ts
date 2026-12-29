import { describe, expect, it } from 'vitest'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { SELECTIONS, UNASSIGNED_REQ_NODE } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  ROOT_B,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  SWITCHED,
  bOn,
  mountKindSwitchFrame,
  rootOn,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const UNASSIGNED = { ownership: 'unassigned', viewMode: 'draft' } as const

const WITHOUT_SWITCH: [string, FlowGraphSelection][] = [
  ['sequence root', rootOn({ ownership: 'v01', viewMode: null })],
  ['conflict root', rootOn({ ownership: 'conflict', viewMode: 'revision' })],
  ['sequence report document', SELECTIONS.sequence],
  ['sequence slot without a document', SELECTIONS.sequenceNoDocument],
  ['graph test document', SELECTIONS.graph],
  ['graph gate', SELECTIONS.graphGate],
  ['conflict design document', SELECTIONS.conflict],
  ['unassigned R without a document', rootOn(UNASSIGNED, { ...UNASSIGNED_REQ_NODE, document: null })],
  ['unassigned N', rootOn(UNASSIGNED, { ...UNASSIGNED_REQ_NODE, docType: 'N', kind: 'research', document: { ...UNASSIGNED_REQ_NODE.document!, typeCode: 'N' } })],
]

describe('the kind switch in the Inspector frame (real registry)', () => {
  it('puts the switch of an unassigned R root in the header as its kind badge', async () => {
    kindSwitchServer({ quietReads: true })
    const screen = await mountKindSwitchFrame(SELECTIONS.unassigned)
    expect(screen.wrapper.get('[data-test="designer-inspector-header"]').find('[data-test="inspector-kind-switch"]').exists()).toBe(true)
    expect(screen.openButton().text()).toBe('요구사항 ▾')
    // The static badge gives way to the switch.
    expect(screen.wrapper.findAll('[data-test="designer-inspector-kind"]')).toHaveLength(0)
  })

  it.each(['answer', 'fail'] as const)('sends nothing when the state read that is pending at a cleared selection ends with %s', async (end) => {
    const server = kindSwitchServer({ quietReads: true })
    const read = server.holdNextDocumentRead()
    const screen = await mountKindSwitchFrame(SELECTIONS.unassigned)
    await waitUntil(() => server.documentReads(ROOT_R).some((request) => request.query.include === 'root_conversion'))
    expect(screen.openButton().exists()).toBe(true)

    await screen.wrapper.setProps({ selection: null })
    await settle(2)
    expect(screen.find('inspector-kind-switch').exists()).toBe(false)
    read[end]()
    await settle(2)

    expect(server.converts()).toEqual([])
    expect(screen.wrapper.emitted('host')).toBeUndefined()
  })

  it('lets a host intent of the switch leave the frame as its host event', async () => {
    kindSwitchServer({ quietReads: true })
    const screen = await mountKindSwitchFrame(SELECTIONS.unassigned)
    await screen.switchKind()
    expect(screen.wrapper.emitted('host')).toEqual([[SWITCHED]])
  })

  it.each(WITHOUT_SWITCH)('has no switch on a %s', async (_label, selection) => {
    const server = kindSwitchServer({ quietReads: true })
    const screen = await mountKindSwitchFrame(selection)
    expect(screen.find('inspector-kind-switch').exists()).toBe(false)
    expect(screen.openButton().exists()).toBe(false)
    expect(server.converts()).toEqual([])
  })

  it.each([
    ['draft view', { viewMode: 'draft' }, '요구사항 ▾'],
    ['latest revision view', { viewMode: 'revision', viewRevisionNo: 2, latestRevisionNo: 2 }, '요구사항 ▾'],
    ['past revision view', { viewMode: 'revision', viewRevisionNo: 1, latestRevisionNo: 2 }, '요구사항 🔒'],
  ] as const)('shows the switch of a Graph root in its %s', async (_label, view, badge) => {
    kindSwitchServer({ quietReads: true })
    const screen = await mountKindSwitchFrame(rootOn({ ownership: 'graph', ...view }))
    expect(screen.openButton().text()).toBe(badge)
  })

  it('offers the way back on a B root of an unassigned Flow', async () => {
    const server = kindSwitchServer({ quietReads: true })
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const screen = await mountKindSwitchFrame(bOn(UNASSIGNED))
    expect(screen.openButton().text()).toBe('버그 ▾')
  })
})
