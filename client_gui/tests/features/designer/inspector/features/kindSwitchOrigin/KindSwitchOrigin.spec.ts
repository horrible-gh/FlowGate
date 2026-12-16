import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  FLOW,
  ROOT_B,
  ROOT_R,
  kindSwitchServer,
  type KindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  bOn,
  mountKindSwitchFrame,
  mountSwitch,
  type SwitchScreen,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'

const UNASSIGNED = { ownership: 'unassigned', viewMode: 'draft' } as const
const SEQUENCE = { ownership: 'v01', viewMode: null } as const

/** The server of a B root that was made from the R root by a succession. */
function succeededServer(): KindSwitchServer {
  const server = kindSwitchServer({ quietReads: true })
  server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
  server.convertedFrom = { doc_id: ROOT_R, mode: 'succession', at: '2026-10-16T10:20:44+09:00', by: 'u_hong', children: 3 }
  return server
}

const linksOf = (screen: SwitchScreen) =>
  screen.wrapper.get('[data-test="designer-inspector-header"]').findAll('[data-test="kind-switch-converted-from"]')

async function frameOn(selection: FlowGraphSelection): Promise<SwitchScreen> {
  const screen = await mountKindSwitchFrame(selection)
  onTestFinished(closeAllDocumentWindows)
  return screen
}

describe('the document a succeeded root came from, in the Frame with the real registry', () => {
  beforeEach(() => {
    closeAllDocumentWindows()
  })

  it.each([
    ['unassigned', UNASSIGNED, true],
    ['v01', SEQUENCE, false],
  ] as const)('links it once in the header on a %s Flow and opens it (switch shown: %s)', async (_label, graph, switchShown) => {
    const server = succeededServer()
    const screen = await frameOn(bOn(graph))
    const links = linksOf(screen)
    expect(links).toHaveLength(1)
    expect(links[0].text()).toBe('전환 전 문서: 0001-R')
    expect(screen.find('inspector-kind-switch').exists()).toBe(switchShown)
    // The link is read with the plain document read, without the switch judgement.
    expect(server.documentReads(ROOT_B).some((request) => request.query.include === undefined)).toBe(true)

    await links[0].trigger('click')
    // That exact id, as history, with the target it was pressed on (for its Q&A).
    expect(documentWindowList()).toEqual([
      expect.objectContaining({
        id: `exact:${ROOT_R}`,
        docId: ROOT_R,
        exact: true,
        mode: 'view',
        aside: expect.objectContaining({ props: expect.objectContaining({ history: true, target: expect.objectContaining({ docId: ROOT_R, flowId: FLOW }) }) }),
      }),
    ])
  })

  it('stays when the new document takes its workflow decision (unassigned -> sequence)', async () => {
    succeededServer()
    const screen = await frameOn(bOn(UNASSIGNED))
    expect(linksOf(screen)).toHaveLength(1)
    await screen.wrapper.setProps({ selection: bOn(SEQUENCE) })
    await settle(2)
    expect(screen.find('inspector-kind-switch').exists()).toBe(false)
    expect(linksOf(screen)).toHaveLength(1)

    await linksOf(screen)[0].trigger('click')
    expect(documentWindowList().map((entry) => entry.docId)).toEqual([ROOT_R])
  })

  it.each([
    ['unassigned', UNASSIGNED],
    ['v01', SEQUENCE],
  ] as const)('is absent without a succession on a %s Flow', async (_label, graph) => {
    const server = succeededServer()
    server.convertedFrom = null
    const screen = await frameOn(bOn(graph))
    expect(linksOf(screen)).toHaveLength(0)
  })

  it('is not drawn by the switch alone', async () => {
    succeededServer()
    const screen = await mountSwitch(targetOf(bOn(UNASSIGNED)))
    expect(screen.find('inspector-kind-switch').exists()).toBe(true)
    expect(screen.find('kind-switch-converted-from').exists()).toBe(false)
  })
})
