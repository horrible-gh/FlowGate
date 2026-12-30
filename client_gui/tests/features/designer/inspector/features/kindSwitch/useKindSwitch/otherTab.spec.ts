import { describe, expect, it } from 'vitest'
import { OTHER, OTHER_ROOT, START_KEY, kindSwitchCanvasServer } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchCanvasServer'
import { openKindSwitchColumn } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchColumn'
import { FLOW, ROOT_B, ROOT_R } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { SWITCH_ID } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'

describe("another Flow tab is activated while the switch waits (refresh-flow names the switch's Flow)", () => {
  it("reads only the switch's Flow, at once, after a success when the other Flow shows a switch too", async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    const release = server.holdNextConvert()
    await column.switchKind()
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])

    await column.openOther()
    await column.select(`doc:${OTHER_ROOT}`, OTHER)
    expect(column.center.state.activeFlowId).toBe(OTHER)
    expect(column.openButton().attributes('data-to')).toBe('B')
    const otherGraph = column.graphOf(OTHER)
    release()
    await settle(6)
    expect(server.rootId).toBe(ROOT_B)
    // The switch's Flow is read again in its own (inactive) tab: the old key is gone there.
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_B}`, docType: 'B', docId: ROOT_B }])
    expect(column.center.state.views[FLOW].selectedNodeId).toBeNull()
    // The active Flow is not read, and keeps its Canvas and its selection.
    expect(server.canvasReads(OTHER)).toHaveLength(1)
    expect(column.graphOf(OTHER)).toBe(otherGraph)
    expect(column.center.state.activeFlowId).toBe(OTHER)
    expect(column.center.activeSelection.value?.node.id).toBe(`doc:${OTHER_ROOT}`)
    expect(column.openButton().attributes('data-to')).toBe('B')
    expect(column.line().exists()).toBe(false)

    // Back on the switch's Flow: already up to date, nothing is read on return.
    await column.activate(FLOW)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.center.activeSelection.value).toBeNull()
    expect(column.find('designer-inspector-empty').exists()).toBe(true)
    await column.select(`doc:${ROOT_B}`)
    expect(column.openButton().attributes('data-to')).toBe('R')

    // Switching tabs again reads neither Flow.
    await column.activate(OTHER)
    await column.activate(FLOW)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(server.canvasReads(OTHER)).toHaveLength(1)
    expect(server.converts()).toHaveLength(1)
  })

  it('leaves the other Flow unread with its state kept after a success when nothing is selected there (no switch on screen)', async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    const release = server.holdNextConvert()
    await column.switchKind()

    await column.openOther()
    expect(column.center.activeSelection.value).toBeNull()
    expect(column.find('inspector-kind-switch').exists()).toBe(false)
    const otherGraph = column.graphOf(OTHER)
    release()
    await settle(6)
    expect(server.rootId).toBe(ROOT_B)
    // Only the switch's Flow is read; the active one keeps its read count, Canvas and (empty) selection.
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(server.canvasReads(OTHER)).toHaveLength(1)
    expect(column.graphOf(OTHER)).toBe(otherGraph)
    expect(column.canvasNodes(OTHER)).toEqual([{ id: `doc:${OTHER_ROOT}`, docType: 'R', docId: OTHER_ROOT }])
    expect(column.center.state.activeFlowId).toBe(OTHER)
    expect(column.center.state.views[OTHER].selectedNodeId).toBeNull()
    expect(column.find('designer-inspector-empty').exists()).toBe(true)

    await column.activate(FLOW)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_B}`, docType: 'B', docId: ROOT_B }])
    expect(column.center.activeSelection.value).toBeNull()
    expect(column.find('designer-inspector-empty').exists()).toBe(true)
    expect(server.canvasReads(OTHER)).toHaveLength(1)
  })

  it("reads the switch's Flow, not the active one, after a refusal that moves the Flow (ownership conflict 409)", async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    server.ownership = 'conflict'
    const release = server.holdNextConvert()
    await column.switchKind()

    await column.openOther()
    await column.select(`doc:${OTHER_ROOT}`, OTHER)
    const otherGraph = column.graphOf(OTHER)
    release()
    await settle(6)
    expect(server.rootId).toBe(ROOT_R)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: START_KEY, docType: 'R', docId: ROOT_R }])
    expect(column.center.state.views[FLOW].selectedNodeId).toBeNull()
    expect(server.canvasReads(OTHER)).toHaveLength(1)
    expect(column.graphOf(OTHER)).toBe(otherGraph)
    expect(column.center.activeSelection.value?.node.id).toBe(`doc:${OTHER_ROOT}`)
    // The refusal belongs to the Node it was made for: the other Flow's root shows no reason.
    expect(column.line().exists()).toBe(false)

    await column.activate(FLOW)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.center.activeSelection.value).toBeNull()
    await column.select(START_KEY)
    expect(column.find('inspector-kind-switch').exists()).toBe(false)
  })

  it('still reads the switch\'s Flow when the selection was cleared in that Flow while the switch waits', async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    const release = server.holdNextConvert()
    await column.switchKind()
    column.center.selectNode(FLOW, null)
    await settle(4)
    expect(column.find('inspector-kind-switch').exists()).toBe(false)
    release()
    await settle(6)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_B}`, docType: 'B', docId: ROOT_B }])
    expect(column.center.activeSelection.value).toBeNull()
  })

  it("reads no Flow when the switch's Flow tab was closed while the switch waits", async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    const release = server.holdNextConvert()
    await column.switchKind()
    await column.openOther()
    const otherGraph = column.graphOf(OTHER)
    column.center.closeFlow(FLOW)
    await settle(4)
    release()
    await settle(6)
    expect(server.rootId).toBe(ROOT_B)
    expect(server.canvasReads(FLOW)).toHaveLength(1)
    expect(server.canvasReads(OTHER)).toHaveLength(1)
    expect(column.graphOf(OTHER)).toBe(otherGraph)
    expect(column.center.state.activeFlowId).toBe(OTHER)
  })
})
