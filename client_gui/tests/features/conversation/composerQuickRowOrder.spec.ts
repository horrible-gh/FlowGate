import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import {
  LIST, add, buttons, dom, editToggle, items, openRow, openWithEdit, qm, titles, writes,
} from '@testkit/seed/features/conversation/composerQuickRowHarness'
import type { VueWrapper } from '@vue/test-utils'

// flowgate.v02test.0072 card 3: the reorder of the quick message row, and its labels in each language.
const drag = async (w: VueWrapper, from: number, to: number) => {
  await items(w)[from].trigger('dragstart')
  await items(w)[to].trigger('dragover')
  await items(w)[to].trigger('drop')
  await items(w)[from].trigger('dragend')
  await settle(3)
}
const patchSorts = () => writes('PATCH').map((r) => ({ id: r.path.split('/').at(-1), sort: (r.body as { sort_order: number }).sort_order }))
const refused = (times: number) => Array.from({ length: times }, () => httpError(400, { detail: 'server' }))

describe('order', () => {
  it('dragging a button onto another one reorders the row at once and saves the new order', async () => {
    const w = await openWithEdit()
    await editToggle(w).trigger('click')
    await drag(w, 0, 2)
    expect(titles(w)).toEqual(['짧게', '표로', '근거'])
    expect(writes('PATCH')).toHaveLength(3)
    expect(patchSorts()).toEqual(expect.arrayContaining([{ id: '2', sort: 1 }, { id: '3', sort: 2 }, { id: '1', sort: 3 }]))
  })

  it('goes back to the previous order and says so briefly when the order cannot be saved', async () => {
    const w = await openRow(LIST, { canEdit: true })
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', ...refused(3), apiFake.ok({}))
    await editToggle(w).trigger('click')
    await drag(w, 2, 0)
    expect(titles(w)).toEqual(['근거', '짧게', '표로'])
    expect(w.get('[data-test="conv-quick-notice"]').text()).toBe('순서를 저장하지 못해 원래대로 되돌렸습니다.')
    // the previous order is written back to the server too, not only shown again
    expect(writes('PATCH')).toHaveLength(6)
    expect(writes('PATCH').slice(3).map((r) => ({ id: r.path.split('/').at(-1), sort: (r.body as { sort_order: number }).sort_order })))
      .toEqual(expect.arrayContaining([{ id: '1', sort: 1 }, { id: '2', sort: 2 }, { id: '3', sort: 3 }]))
  })

  it('says the order could not be put back when the server refuses that too, and shows the server order', async () => {
    const w = await openRow(LIST, { canEdit: true })
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', ...refused(6))
    serveComposerReplies([qm(1, '근거', '근거를 붙여 주세요.', 'sticky'), qm(3, '표로', '표로 정리해 주세요.', 'once', 2), qm(2, '짧게', '짧게 답해 주세요.', 'once', 3)], { canEdit: true })
    await editToggle(w).trigger('click')
    await drag(w, 2, 0)
    expect(titles(w)).toEqual(['근거', '표로', '짧게'])
    expect(w.get('[data-test="conv-quick-notice"]').text()).toBe('순서를 저장하지 못했고 원래대로도 되돌리지 못해 서버의 현재 순서를 보여 줍니다.')
  })

  it('a drag outside edit mode does nothing', async () => {
    const w = await openWithEdit()
    expect(items(w)[0].attributes('draggable')).toBe('false')
    await drag(w, 0, 2)
    expect(writes('PATCH')).toHaveLength(0)
    expect(titles(w)).toEqual(['근거', '짧게', '표로'])
  })

  it('Alt+Right on a focused button in edit mode moves it one place', async () => {
    const w = await openWithEdit()
    await editToggle(w).trigger('click')
    await buttons(w)[0].trigger('keydown', { key: 'ArrowRight', altKey: true })
    await settle(3)
    expect(titles(w)).toEqual(['짧게', '근거', '표로'])
    expect(writes('PATCH')).toHaveLength(2)
    expect(patchSorts()).toEqual(expect.arrayContaining([{ id: '2', sort: 1 }, { id: '1', sort: 2 }]))
  })
})

describe('languages', () => {
  it.each([
    ['en', 'Add', 'Edit', 'Add quick message'],
    ['ja', '追加', '編集', 'クイックメッセージを追加'],
    ['ko', '추가', '편집', '퀵메시지 추가'],
  ] as const)('shows the %s strings of the row and the window', async (locale, addText, editText, dialogTitle) => {
    const w = await openWithEdit(LIST, locale)
    expect(add(w).attributes('aria-label')).toBe(addText)
    expect(editToggle(w).attributes('aria-label')).toBe(editText)
    await add(w).trigger('click')
    expect(dom('[data-test="qm-dialog-title"]')!.text()).toBe(dialogTitle)
    expect(document.body.textContent).not.toMatch(/gui\.quickMessages/)
  })
})
