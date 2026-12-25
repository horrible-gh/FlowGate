import { afterEach, describe, expect, it, vi } from 'vitest'
import { createDropTracker } from '@/features/designer/center/canvas/dropTarget'
import { elementsFromPointFake } from '@testkit/browser/elementsFromPointFake'

const place = (attributes: Record<string, string>) => {
  const element = document.body.appendChild(document.createElement('div'))
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value)
  return element
}

const event = new MouseEvent('mousemove', { clientX: 5, clientY: 5 })
const scope = (more: Partial<Parameters<ReturnType<typeof createDropTracker>['follow']>[1]> = {}) =>
  ({ flowId: 'f1', shown: null, dragged: new Set(['gn_a']), canDrop: () => true, ...more })

afterEach(() => {
  document.body.innerHTML = ''
})

describe('where dragged cards can be dropped', () => {
  it('marks the one place under the pointer, whether it takes them, and clears it on leaving', () => {
    const { over } = elementsFromPointFake()
    const tracker = createDropTracker()
    const [subflow, row] = [place({ 'data-subflow-drop': 'gn_s' }), place({ 'data-subflow-drop': 'gn_t', 'data-subflow-flow': 'f1' })]
    const canDrop = vi.fn((key: string | null) => key === 'gn_s')
    over(subflow)
    expect(tracker.follow(event, scope({ canDrop }))).toMatchObject({ subflow: 'gn_s', ok: true })
    tracker.follow(event, scope({ canDrop }))
    expect([subflow.dataset.dropState, canDrop.mock.calls.length]).toEqual(['ok', 1])
    over(row)
    tracker.follow(event, scope({ canDrop }))
    expect([subflow.dataset.dropState, row.dataset.dropState]).toEqual([undefined, 'no'])
    over()
    expect(tracker.follow(event, scope({ canDrop }))).toBeNull()
    expect(row.dataset.dropState).toBeUndefined()
  })

  it('sees through a dragged card, and takes neither the shown Canvas nor another Flow', () => {
    const { over } = elementsFromPointFake()
    const tracker = createDropTracker()
    const [dragged, main] = [place({ 'data-subflow-drop': 'gn_a' }), place({ 'data-subflow-drop': '' })]
    over(dragged, main)
    expect(tracker.follow(event, scope({ shown: 'gn_s' }))).toMatchObject({ subflow: null, ok: true })
    expect(tracker.follow(event, scope())).toBeNull()
    over(place({ 'data-subflow-drop': 'gn_s', 'data-subflow-flow': 'f2' }))
    expect(tracker.follow(event, scope())).toBeNull()
  })
})
