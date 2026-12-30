import { beforeEach, describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { elementsFromPointFake } from '@testkit/browser/elementsFromPointFake'
import { flowOf, holdCard, shownAt } from '@testkit/seed/features/designer/center/canvas/vueFlowHandle'
import { measuredCanvas, mountCanvasScreen, type CanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'
import { SUBFLOW_KEY, innerGraph, mainGraph } from '@testkit/seed/features/designer/center/subflowFlow'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'

// The start and end cards inside a subflow lead back to the main Canvas, by a double click or their button. jsdom replays
// no d3 gesture, so a press is a mousedown on the Canvas itself and a drag is the own drag events of Vue Flow.
const FLOW = 'f1'
const INSIDE = `${FLOW}#${SUBFLOW_KEY}`
const MAIN_VIEW = { x: -30, y: -40, zoom: 1.5 }
const FOOTER_TOP = 80
const OPEN_MAIN = '[data-test="designer-canvas-node-open-main"]'

let clock: FakeClock
let screen: CanvasScreen
let commands: string[]

const canvasEl = () => screen.wrapper.get('[data-test="designer-canvas"]').element
const card = (id: string) => screen.wrapper.get(`[data-test="designer-canvas-node"][data-node-id="${id}"]`)
const openSubflow = () => screen.center.activeSubflow.value?.key ?? null
const selected = () => screen.center.activeSelectedNode.value?.id ?? null

function send(target: Element, type: string, detail: number, clientY = 0) {
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, detail, clientY }))
}

/** The first press of a click, anywhere on the Canvas. */
const press = () => send(canvasEl(), 'mousedown', 1)

/** The clicks of a double click on a card, `clientY` down the screen (the footer strip starts at FOOTER_TOP). */
async function doubleClick(id: string, clientY = 10) {
  const el = card(id).element
  press()
  send(el, 'click', 1, clientY)
  send(canvasEl(), 'mousedown', 2)
  send(el, 'click', 2, clientY)
  send(el, 'dblclick', 2, clientY)
  await settle(4)
}

/** The time a Canvas just shown takes no click is over. */
const shownForAWhile = () => clock.advance(400)

async function openInside() {
  screen.center.openCanvas(FLOW, SUBFLOW_KEY)
  await settle(4)
  for (const footer of screen.wrapper.findAll('.flow-node-footer')) elementSize(footer.element, { top: FOOTER_TOP, width: 176, height: 26 })
}

/** The inside of the subflow, entered from a main Canvas that was moved, zoomed and had another card selected. */
async function mountInside(run?: FlowRunInfo) {
  const withRun = (graph: FlowGraph): FlowGraph => (run ? { ...graph, run } : graph)
  const command = (name: string) => async () => {
    commands.push(name)
    return run!
  }
  const source: Partial<FlowGraphSource> = {
    loadGraph: async (_p, _f, _view, subflow) => withRun(subflow ? innerGraph() : mainGraph()),
    ...(run ? { loadRun: async () => run } : {}),
    startRun: command('start'),
    stopRun: command('stop'),
    resumeRun: command('resume'),
    pauseRun: command('pause'),
  }
  screen = await mountCanvasScreen({ graph: mainGraph(), source })
  screen.center.selectNode(FLOW, 'gn_a')
  screen.center.commitViewport(FLOW, { ...MAIN_VIEW })
  await settle(4)
  await openInside()
  await shownForAWhile()
  expect(openSubflow()).toBe(SUBFLOW_KEY)
}

function expectMainAsLeft() {
  expect(openSubflow()).toBeNull()
  expect(selected()).toBe(SUBFLOW_KEY)
  expect(canvasEl().getAttribute('data-selected-node-ids')).toBe(SUBFLOW_KEY)
  expect(screen.center.activeView.value!.viewport).toEqual(MAIN_VIEW)
  expect(flowOf(FLOW).viewport.value).toEqual(MAIN_VIEW)
}

beforeEach(() => {
  measuredCanvas()
  clock = fakeClock()
  commands = []
})

describe('start and end cards lead back to the main Canvas', () => {
  it.each(['gn_in', 'gn_out'])('a double click on %s returns to the main Canvas as it was left, with the subflow selected', async (id) => {
    await mountInside()
    await doubleClick(id)
    expectMainAsLeft()
  })

  it.each(['gn_in', 'gn_out'])('the button of %s does the same, and one click on the card only selects it', async (id) => {
    await mountInside()
    press()
    send(card(id).element, 'click', 1, 10)
    await settle(4)
    expect([openSubflow(), selected()]).toEqual([SUBFLOW_KEY, id])
    press()
    send(card(id).get(OPEN_MAIN).element, 'click', 1, 90)
    await settle(4)
    expectMainAsLeft()
  })

  it.each(['running', 'paused', 'stopping'])('both ways work while the run is %s and send no run command', async (status) => {
    await mountInside({ runId: 'run_1', status, openNodeKeys: [] })
    expect(screen.center.runMarks(FLOW).lock).toBe('run')
    await doubleClick('gn_in')
    expectMainAsLeft()
    await openInside()
    await shownForAWhile()
    await card('gn_out').get(OPEN_MAIN).trigger('click')
    await settle(4)
    expectMainAsLeft()
    expect(commands).toEqual([])
  })

  it('a work card inside and a work card on the main Canvas open nothing on a double click', async () => {
    await mountInside()
    await doubleClick('gn_b')
    expect([openSubflow(), selected()]).toEqual([SUBFLOW_KEY, 'gn_b'])
    await doubleClick('gn_in')
    await shownForAWhile()
    await doubleClick('gn_a')
    expect([openSubflow(), selected()]).toEqual([null, 'gn_a'])
    await doubleClick(SUBFLOW_KEY)
    expect(openSubflow()).toBe(SUBFLOW_KEY)
  })
})

describe('double clicks and clicks that are not meant for the Canvas shown', () => {
  it('ignores a double click on the footer strip', async () => {
    await mountInside()
    await doubleClick('gn_in', FOOTER_TOP)
    expect(openSubflow()).toBe(SUBFLOW_KEY)
    await doubleClick('gn_in', FOOTER_TOP - 1)
    expect(openSubflow()).toBeNull()
  })

  it('ignores the double click a card move ends in, until the next press', async () => {
    await mountInside()
    press()
    const held = holdCard(INSIDE, 'gn_in')
    await held.moveTo(40, 60)
    await held.drop()
    send(card('gn_in').element, 'dblclick', 2, 10)
    await settle(4)
    expect(openSubflow()).toBe(SUBFLOW_KEY)
    await doubleClick('gn_in')
    expect(openSubflow()).toBeNull()
  })

  it('ignores the double click after a card was dropped on a place and put back', async () => {
    const { over } = elementsFromPointFake()
    await mountInside()
    press()
    const held = holdCard(INSIDE, 'gn_in')
    over(screen.wrapper.get('[data-subflow-drop=""]').element as HTMLElement)
    await held.moveTo(40, 60)
    await held.drop()
    expect(shownAt(INSIDE, 'gn_in')).toEqual({ x: 0, y: 0 })
    send(card('gn_in').element, 'dblclick', 2, 10)
    await settle(4)
    expect(openSubflow()).toBe(SUBFLOW_KEY)
  })

  it('takes the double click of a hand that shook and left the card where it was', async () => {
    await mountInside()
    press()
    const held = holdCard(INSIDE, 'gn_in')
    await held.moveTo(1, 0)
    await held.moveTo(0, 0)
    await held.drop()
    send(card('gn_in').element, 'dblclick', 2, 10)
    await settle(4)
    expect(openSubflow()).toBeNull()
  })

  it('ignores a second click whose first press was on the Canvas before', async () => {
    await mountInside()
    const before = selected()
    send(card('gn_b').element, 'click', 2, 10)
    send(card('gn_in').element, 'dblclick', 2, 10)
    send(card('gn_in').get(OPEN_MAIN).element, 'click', 2, 90)
    const flow = flowOf(INSIDE)
    flow.emits.nodeClick({ event: new MouseEvent('click', { detail: 2 }), node: flow.findNode('gn_b')! })
    await settle(4)
    expect([openSubflow(), selected()]).toEqual([SUBFLOW_KEY, before])
  })

  it('keeps the subflow selected when its way back is pressed twice, and takes clicks again after a moment', async () => {
    await mountInside()
    press()
    send(card('gn_in').get(OPEN_MAIN).element, 'click', 1, 90)
    await settle(4)
    // The second click may come as a new one (detail 1) on the Canvas just shown. The clock moves a little first: Vue
    // gives no event to a listener attached at that same moment.
    await clock.advance(100)
    press()
    send(card('gn_a').element, 'click', 1, 10)
    send(screen.wrapper.get('.vue-flow__pane').element, 'click', 1, 300)
    await settle(4)
    expectMainAsLeft()
    await shownForAWhile()
    press()
    send(card('gn_a').element, 'click', 1, 10)
    await settle(4)
    expect(selected()).toBe('gn_a')
  })

  it('takes a click made by the keyboard at once', async () => {
    await mountInside()
    await card('gn_in').get(OPEN_MAIN).trigger('click')
    await settle(4)
    expect(openSubflow()).toBeNull()
    await card(SUBFLOW_KEY).get('[data-test="designer-canvas-node-open-subflow"]').trigger('click')
    await settle(4)
    expect(openSubflow()).toBe(SUBFLOW_KEY)
  })
})
