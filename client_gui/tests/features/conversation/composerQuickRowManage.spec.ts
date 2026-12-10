import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import {
  LIST, PROJECT, add, buttons, confirmButtons, dialog, dom, editToggle, fill, items, mountComposer, openRow, openWithEdit,
  serveRowWrites, titles, writes,
} from '@testkit/seed/features/conversation/composerQuickRowHarness'
import { draftUserId } from '@/features/conversation/drafts'
import { loadStickyIds, stickyStorageKey } from '@/features/conversation/quickMessages/useQuickMessages'

// flowgate.v02test.0072 card 3: add / edit / delete on the quick message row itself.
describe('permission', () => {
  it('without project.settings.edit there is no add, edit or right-click edit, but the buttons still turn on and off', async () => {
    serveComposerReplies(LIST)
    const w = await mountComposer()
    await waitUntil(() => buttons(w).length === 3)
    expect(titles(w)).toEqual(['근거', '짧게', '표로'])
    expect(add(w).exists()).toBe(false)
    expect(editToggle(w).exists()).toBe(false)
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    items(w)[0].element.dispatchEvent(event)
    await settle(3)
    expect(event.defaultPrevented).toBe(false)
    expect(dialog()).toBeNull()
    await buttons(w)[1].trigger('click')
    expect(buttons(w)[1].attributes('data-state')).toBe('on')
  })

  it('a failed permission read counts as no permission', async () => {
    serveComposerReplies(LIST)
    apiFake.on('GET /api/v1/projects/:id/capabilities', forbidden())
    const w = await mountComposer()
    await waitUntil(() => buttons(w).length === 3)
    await settle(3)
    expect(buttons(w)).toHaveLength(3)
    expect(add(w).exists()).toBe(false)
  })

  it('shows add and edit glyphs (words only as name and tooltip) at the right end of the row with the permission', async () => {
    const w = await openWithEdit()
    expect(add(w).text()).toBe('＋')
    expect(add(w).attributes('aria-label')).toBe('추가')
    expect(add(w).attributes('title')).toBe('추가')
    expect(editToggle(w).text()).toBe('✎')
    expect(editToggle(w).attributes('aria-label')).toBe('편집')
    expect(editToggle(w).attributes('title')).toBe('편집')
  })

  it('a hidden row (failed load) offers nothing to manage', async () => {
    const w = await openRow(LIST, { list: forbidden(), canEdit: true })
    expect(w.find('[data-test="conv-quick-row"]').exists()).toBe(false)
    expect(add(w).exists()).toBe(false)
  })
})

describe('add', () => {
  it('opens a small window with title, text and the kind (blue once is the default), saves and shows the new button at the end', async () => {
    const w = await openWithEdit()
    await add(w).trigger('click')
    expect(dialog()).not.toBeNull()
    expect(dom('[data-test="qm-dialog-title"]')!.text()).toBe('퀵메시지 추가')
    expect(dom('[data-test="qm-kind-once"]')!.attributes('aria-checked')).toBe('true')
    expect(dom('[data-test="qm-kind-sticky"]')!.attributes('aria-checked')).toBe('false')
    expect(dom('[data-test="qm-kind-once"]')!.text()).toContain('파랑 · 1회')
    expect(dom('[data-test="qm-kind-sticky"]')!.text()).toContain('빨강 · 계속')
    await fill('새 문구', '새 문구를 붙여 주세요.')
    await dom('[data-test="qm-kind-sticky"]')!.trigger('click')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('POST')).toHaveLength(1)
    expect(writes('POST')[0].body).toEqual({ usage: 'chat', title: '새 문구', message: '새 문구를 붙여 주세요.', kind: 'sticky', sort_order: 4 })
    expect(dialog()).toBeNull()
    expect(titles(w)).toEqual(['근거', '짧게', '표로', '새 문구'])
    expect(buttons(w)[3].attributes('title')).toBe('[빨강 · 계속] 새 문구를 붙여 주세요.')
  })

  it('does not save a blank title or a blank text and says why inside the window', async () => {
    const w = await openWithEdit()
    await add(w).trigger('click')
    await fill('   ', '문구')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('POST')).toHaveLength(0)
    expect(dom('[data-test="qm-problem"]')!.text()).toBe('제목을 입력해 주세요.')
    await fill('제목', '  ')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('POST')).toHaveLength(0)
    expect(dom('[data-test="qm-problem"]')!.text()).toBe('보낼 문구를 입력해 주세요.')
    expect(dialog()).not.toBeNull()
    expect(titles(w)).toHaveLength(3)
  })

  it('stops a title over 12 characters at the input', async () => {
    const w = await openWithEdit()
    await add(w).trigger('click')
    await dom('[data-test="qm-title"]')!.setValue('1234567890abcdef')
    expect((dom('[data-test="qm-title"]')!.element as HTMLInputElement).value).toBe('1234567890ab')
    expect(dom('[data-test="qm-title"]')!.attributes('maxlength')).toBe('12')
  })

  it('keeps the window open with a notice when saving fails, and Cancel closes it without saving', async () => {
    const w = await openWithEdit()
    apiFake.on('POST /api/v1/projects/:id/messages', httpError(400, { detail: 'server' }))
    await add(w).trigger('click')
    await fill('제목', '문구')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(dom('[data-test="qm-failed"]')!.text()).toContain('저장하지 못했습니다')
    expect(dialog()).not.toBeNull()
    expect(titles(w)).toHaveLength(3)
    await dom('[data-test="qm-cancel"]')!.trigger('click')
    expect(dialog()).toBeNull()
  })

  it('shows the empty-list text and the add button when there is none, and the first added button appears', async () => {
    const w = await openWithEdit([])
    expect(w.get('[data-test="conv-quick-empty"]').text()).toBe('등록된 퀵메시지가 없습니다')
    expect(add(w).exists()).toBe(true)
    expect(editToggle(w).exists()).toBe(false)
    serveRowWrites(1)
    await add(w).trigger('click')
    await fill('첫째', '첫 문구')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('POST')[0].body).toEqual({ usage: 'chat', title: '첫째', message: '첫 문구', kind: 'once', sort_order: 1 })
    expect(titles(w)).toEqual(['첫째'])
    expect(w.find('[data-test="conv-quick-empty"]').exists()).toBe(false)
  })
})

describe('edit', () => {
  it('a right click on a button opens its edit window (the same window as add) and the change shows in the row', async () => {
    const w = await openWithEdit()
    const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    items(w)[1].element.dispatchEvent(event)
    await settle(3)
    expect(event.defaultPrevented).toBe(true)
    expect(dom('[data-test="qm-dialog-title"]')!.text()).toBe('퀵메시지 수정')
    expect((dom('[data-test="qm-title"]')!.element as HTMLInputElement).value).toBe('짧게')
    expect((dom('[data-test="qm-message"]')!.element as HTMLTextAreaElement).value).toBe('짧게 답해 주세요.')
    expect(dom('[data-test="qm-kind-once"]')!.attributes('aria-checked')).toBe('true')
    await fill('아주 짧게', '한 줄로 답해 주세요.')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('PATCH')).toHaveLength(1)
    expect(writes('PATCH')[0].path).toBe(`/api/v1/projects/${PROJECT}/messages/2`)
    expect(writes('PATCH')[0].body).toEqual({ title: '아주 짧게', message: '한 줄로 답해 주세요.', kind: 'once' })
    expect(titles(w)).toEqual(['근거', '아주 짧게', '표로'])
    expect(buttons(w)[1].attributes('title')).toBe('[파랑 · 1회] 한 줄로 답해 주세요.')
    expect(dialog()).toBeNull()
  })

  it('a blank title is not saved on edit either', async () => {
    const w = await openWithEdit()
    items(w)[0].element.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
    await settle(3)
    await dom('[data-test="qm-title"]')!.setValue('')
    await dom('[data-test="qm-save"]')!.trigger('click')
    await settle(3)
    expect(writes('PATCH')).toHaveLength(0)
    expect(dom('[data-test="qm-problem"]')).not.toBeNull()
  })

  it('the edit toggle dots the buttons, a press opens the edit window instead of turning the button on, done ends it', async () => {
    const w = await openWithEdit()
    await editToggle(w).trigger('click')
    expect(editToggle(w).text()).toBe('✓')
    expect(editToggle(w).attributes('aria-label')).toBe('완료')
    expect(buttons(w).every((b) => b.classes().includes('is-editing'))).toBe(true)
    await buttons(w)[1].trigger('click')
    expect(buttons(w)[1].attributes('data-state')).toBe('off')
    expect(dom('[data-test="qm-dialog-title"]')!.text()).toBe('퀵메시지 수정')
    await dom('[data-test="qm-cancel"]')!.trigger('click')
    await editToggle(w).trigger('click')
    expect(editToggle(w).text()).toBe('✎')
    expect(editToggle(w).attributes('aria-label')).toBe('편집')
    expect(buttons(w).some((b) => b.classes().includes('is-editing'))).toBe(false)
    await buttons(w)[1].trigger('click')
    expect(buttons(w)[1].attributes('data-state')).toBe('on')
  })

  it('Alt+1..9 does not turn buttons on or off while editing', async () => {
    const w = await openWithEdit()
    await editToggle(w).trigger('click')
    await w.get('[data-test="conv-input"]').trigger('keydown', { key: '2', code: 'Digit2', altKey: true })
    expect(buttons(w)[1].attributes('data-state')).toBe('off')
  })
})

describe('delete', () => {
  it('the delete glyph asks once; confirming deletes the button, and a deleted sticky button is gone from the stored on-state too', async () => {
    const w = await openWithEdit()
    await buttons(w)[0].trigger('click')
    expect(loadStickyIds(draftUserId(), PROJECT)).toEqual([1])
    await editToggle(w).trigger('click')
    await w.findAll('[data-test="conv-quick-del"]')[0].trigger('click')
    expect(writes('DELETE')).toHaveLength(0)
    expect(document.body.textContent).toContain('"근거" 퀵메시지를 삭제합니다.')
    await confirmButtons()[0].trigger('click')
    expect(writes('DELETE')).toHaveLength(0)
    expect(titles(w)).toHaveLength(3)
    await w.findAll('[data-test="conv-quick-del"]')[0].trigger('click')
    await confirmButtons()[1].trigger('click')
    await settle(3)
    expect(writes('DELETE')).toHaveLength(1)
    expect(writes('DELETE')[0].path).toBe(`/api/v1/projects/${PROJECT}/messages/1`)
    expect(titles(w)).toEqual(['짧게', '표로'])
    expect(loadStickyIds(draftUserId(), PROJECT)).toEqual([])
    expect(localStorage.getItem(stickyStorageKey(draftUserId(), PROJECT))).toBeNull()
  })

  it('a refused delete keeps the button and says so in the row', async () => {
    const w = await openWithEdit()
    apiFake.on('DELETE /api/v1/projects/:id/messages/:mid', forbidden())
    await editToggle(w).trigger('click')
    await w.findAll('[data-test="conv-quick-del"]')[2].trigger('click')
    await confirmButtons()[1].trigger('click')
    await settle(3)
    expect(titles(w)).toHaveLength(3)
    expect(w.get('[data-test="conv-quick-notice"]').text()).toBe('삭제하지 못했습니다.')
  })
})
