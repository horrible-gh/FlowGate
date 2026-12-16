import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  OPTIONS_ROUTE, TREE_ROUTE, branchOptions, click, createRequests, disabled, el, input, openDialog, optionReads, projectOf, projectTree,
  serveFlowCreate,
} from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveFlowCreate()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('compact dialog and accessible lookup feedback', () => {
  it('uses the shared modal with four labeled fields, branch SVG and only cancel/create in its footer', async () => {
    await openDialog()
    await settle()
    const surface = document.querySelector('.dfm-create-dialog')!
    expect(surface.getAttribute('role')).toBe('dialog')
    expect(surface.getAttribute('aria-modal')).toBe('true')
    expect(surface.querySelector('h2')?.textContent).toBe('새 플로우')
    expect([...surface.querySelectorAll('label')].map((label) => label.textContent)).toEqual(['프로젝트', '그룹', '이름', '베이스 브랜치'])
    expect(surface.querySelector('label[for="dfc-project"]')?.textContent).toBe('프로젝트')
    expect(el<HTMLSelectElement>('project').value).toBe('p')
    expect(surface.querySelector('.dfm-branch-icon')?.getAttribute('aria-hidden')).toBe('true')
    expect(surface.querySelector('.dfm-branch-control .dfm-chevron')).not.toBeNull()
    expect([...surface.querySelectorAll('.dfm-actions button')].map((button) => button.textContent?.trim())).toEqual(['취소', '생성'])
    expect(el('base-retry')).toBeNull()
    expect(el('base-loading')).toBeNull()
    expect(surface.textContent).not.toContain('시안 상태')
    expect(surface.querySelector('.demo, .toast, .reopen')).toBeNull()
  })

  it.each([
    ['ko', '브랜치 목록 다시 불러오기', '브랜치 목록 불러오는 중', '베이스 브랜치를 불러오지 못했습니다.'],
    ['en', 'Reload branches', 'Loading branches', 'Could not load base branches.'],
    ['ja', 'ブランチ一覧を再読み込み', 'ブランチ一覧を読み込み中', 'ベースブランチを読み込めませんでした。'],
  ] as const)('shows a localized icon retry and spinner, never raw diagnostics (%s)', async (locale, retry, loading, failure) => {
    const first = apiFake.hold()
    const second = apiFake.hold()
    const raw = 'Traceback: C:/private/checkout PermissionError stack details'
    apiFake.on(OPTIONS_ROUTE, first.reply)
    await openDialog({}, locale)
    await input('title', 'Preserved')
    expect(el('base-loading').getAttribute('role')).toBe('status')
    expect(el('base-loading').getAttribute('aria-label')).toBe(loading)
    expect(el('base-retry')).toBeNull()
    expect(document.querySelector('.dfm-branch-control .dfm-chevron')).toBeNull()
    expect(el('base').closest('.dfm-control')?.getAttribute('aria-busy')).toBe('true')
    document.querySelector('form[data-test="designer-flow-create"]')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await settle()
    expect(createRequests()).toEqual([])
    first.release(serverError(raw))
    await settle(3)
    expect(el('base-loading')).toBeNull()
    expect(el('base-error').tagName).toBe('P')
    expect(el('base-error').textContent).toBe(failure)
    expect(el('base-error').getAttribute('role')).toBe('status')
    expect(el('base-error').getAttribute('aria-live')).toBe('polite')
    expect(el('base').getAttribute('aria-describedby')).toBe(el('base-error').id)
    expect(el('base').getAttribute('aria-invalid')).toBe('true')
    expect(el('base-retry').parentElement).toBe(el('base').parentElement)
    expect(el('base-retry').getAttribute('aria-label')).toBe(retry)
    expect(el('base-retry').getAttribute('title')).toBe(retry)
    expect(el('base-retry').textContent?.trim()).toBe('')
    expect(el('base-retry').querySelector('svg')).not.toBeNull()
    expect(document.querySelector('.dfm-create-dialog')!.textContent).not.toContain(raw)
    expect(el('base-field').querySelector('[role="alert"]')).toBeNull()
    await click('submit')
    expect(createRequests()).toEqual([])
    apiFake.on(OPTIONS_ROUTE, second.reply)
    const retryButton = el('base-retry')
    retryButton.click()
    retryButton.click()
    await settle(3)
    expect(optionReads()).toHaveLength(2)
    expect(el('base-retry')).toBeNull()
    expect(el('base-loading')).not.toBeNull()
    expect(disabled()).toBe(true)
    expect(el<HTMLInputElement>('title').value).toBe('Preserved')
    second.release(apiFake.ok(branchOptions()))
    await settle(3)
    expect(el('base-loading')).toBeNull()
    expect(el('base-error')).toBeNull()
    expect(el('base').getAttribute('aria-describedby')).toBeNull()
    expect(el('base').getAttribute('aria-invalid')).toBeNull()
    expect(disabled()).toBe(false)
    await input('base', 'feature')
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ title: 'Preserved', work_base_ref: 'feature' })])
  })

  it.each(['ready', 'error', 'moved'])('restores retry focus after %s without stealing another input focus', async (outcome) => {
    apiFake.on(OPTIONS_ROUTE, serverError('temporary failure'))
    await openDialog()
    await settle(3)
    const next = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, next.reply)
    el('base-retry').focus()
    await click('base-retry')
    if (outcome === 'moved') el('title').focus()
    next.release(outcome === 'error' ? serverError('still unavailable') : apiFake.ok(branchOptions()))
    await settle(3)
    expect(document.activeElement).toBe(el(outcome === 'moved' ? 'title' : outcome === 'error' ? 'base-retry' : 'base'))
  })

  it('keeps initial focus, Tab wrapping, Escape, close/cancel and focus return', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const w = await openDialog()
    await settle()
    expect(document.activeElement).toBe(el('title'))
    el('submit').focus()
    el('submit').dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))
    expect(document.activeElement).toBe(el('close'))
    el('close').dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }))
    expect(document.activeElement).toBe(el('submit'))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await click('close')
    await click('cancel')
    expect(w.emitted('close')).toHaveLength(3)
    await w.setProps({ open: false })
    await settle()
    expect(document.activeElement).toBe(opener)
  })

  it('ignores an older project failure without replacing the current branch or feedback', async () => {
    const old = apiFake.hold()
    apiFake.on(TREE_ROUTE, (request) => apiFake.ok(projectTree(projectOf(request))))
    apiFake.on(OPTIONS_ROUTE, (request) => request.path.includes('/p/') ? old.reply : apiFake.ok(branchOptions(['other'], 'other')))
    const w = await openDialog()
    await w.setProps({ projectId: 'q' })
    await settle(3)
    old.release(serverError('old project failed'))
    await settle(3)
    expect(el<HTMLButtonElement>('base').value).toBe('other')
    expect(el('base-error')).toBeNull()
    expect(el('base-retry')).toBeNull()
    expect(disabled()).toBe(false)
  })
})
