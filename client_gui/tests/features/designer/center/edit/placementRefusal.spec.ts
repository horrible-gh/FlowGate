import { describe, expect, it } from 'vitest'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { PLACEMENT_REFUSALS, createDraftEditor } from '@/features/designer/center/edit/draftEditor'
import type { FlowDraftSaveResult } from '@/features/designer/center/graph/flowGraphSource'

describe('a placement rule refusing a draft save', () => {
  it.each([
    ['graph_anchor_closed', '이 카드는 다음 카드가 이미 실행돼서 붙일 수 없습니다. 붙일 수 있는 카드: #3, #6'],
    ['graph_discarded_card_link', '폐기된 카드에는 선을 이을 수 없습니다. 새 선을 지우거나 폐기를 취소하세요.'],
  ])('keeps an arrow refused with %s on screen with the words of the server and does not retry it', async (code, words) => {
    const clock = fakeClock()
    const saves: Array<Deferred<FlowDraftSaveResult>> = []
    const card = (key: string) => ({ key, isNew: false, nodeType: 'document', docType: 'T', paletteItemId: 'task', label: key, assignee: null, kind: 'task', x: 0, y: 0 })
    const editor = createDraftEditor({ nodes: [card('gn_2'), card('gn_7')], edges: [] }, 1, {
      save: () => {
        const pending = deferred<FlowDraftSaveResult>()
        saves.push(pending)
        return pending.promise
      },
      onKeys: () => {},
      onChange: () => {},
      delayMs: 10,
    })
    expect(editor.apply({ type: 'connect', edge: { key: 'tmp_e', isNew: true, source: 'gn_2', target: 'gn_7' } })).toBe(true)
    await clock.advance(10)
    expect(saves).toHaveLength(1)
    saves[0].reject(Object.assign(new Error(words), { code }))
    await settle(4)
    await clock.advance(60000)
    await settle(4)
    expect(editor.status()).toBe('error')
    expect(editor.errorCode()).toBe(code)
    expect(editor.model().edges).toHaveLength(1)
    expect(editor.errorMessage?.()).toBe(words)
    expect(saves).toHaveLength(1) // never sent again by itself
    expect(PLACEMENT_REFUSALS.has('graph_join_card_required')).toBe(true)
  })
})
