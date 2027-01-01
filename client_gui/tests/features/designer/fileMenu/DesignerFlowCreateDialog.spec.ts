import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import {
  CREATE_ROUTE, IMPORT_ROUTE, OPTIONS_ROUTE, TREE_ROUTE, account, branchOptions, click, createRequests, disabled, el, input,
  openDialog, optionReads, projectTree, serveFlowCreate,
} from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveFlowCreate()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('creation names', () => {
  it.each([null, '직접 정한 이름'])('submits the real default or the entered name (%s)', async (custom) => {
    await openDialog()
    await settle()
    expect(el<HTMLInputElement>('title').value).toBe('새 플로우')
    if (custom !== null) await input('title', custom)
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ title: custom ?? '새 플로우' })])
  })
})

describe('remote branch import', () => {
  const remoteOptions = (allowed: boolean, imported: () => boolean) => () => apiFake.ok({
    git_enabled: true, base_branch: 'main', can_import: allowed, branches: [
      { name: 'main', is_project_base: true, remote_only: false },
      { name: 'feature/remote', is_project_base: false, remote_only: !imported() },
    ],
  })
  const importButton = () => document.querySelector<HTMLButtonElement>('[data-test="designer-flow-import-branch"]')!
  const hint = () => el('base-hint').textContent?.trim()
  const importRequests = () => apiFake.requests.filter((request) => request.method === 'POST' && request.path.endsWith('/git/branches/import'))

  it.each([true, false])('lists a muted remote branch under its own group and gates import by permission (%s)', async (allowed) => {
    let imported = false
    const finish = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, remoteOptions(allowed, () => imported))
    apiFake.on(IMPORT_ROUTE, finish.reply)
    await openDialog()
    await settle()
    await input('title', 'Flow')
    // [Import] sits beside the field from the start and is off until a remote branch is chosen.
    expect(importButton().disabled).toBe(true)
    expect(importButton().getAttribute('aria-label')).toBe('가져오기')
    el('base').click()
    await settle()
    const list = el('base-list')
    expect(el('base').getAttribute('aria-expanded')).toBe('true')
    expect([...list.children].map((item) => item.textContent?.trim())).toEqual(['main프로젝트 기본', '원격에만 있음', 'origin/feature/remote가져오기 필요'])
    const option = list.querySelector<HTMLElement>('[data-value="feature/remote"]')!
    expect(option.classList.contains('is-remote')).toBe(true)
    expect(option.querySelector('.dfm-remote-badge')?.textContent).toBe('가져오기 필요')
    await input('base', 'feature/remote')
    expect(el('base-list')).toBeNull()
    expect(el<HTMLButtonElement>('base').value).toBe('feature/remote')
    expect(el('base').textContent?.trim()).toBe('origin/feature/remote · 가져오기 필요')
    expect(disabled()).toBe(true)
    expect(importButton().disabled).toBe(!allowed)
    if (!allowed) {
      expect(el('base-hint').textContent).toContain('원격 브랜치입니다')
      expect(document.querySelector('[data-test="designer-flow-import-tip"]')?.textContent).toBe('프로젝트 설정 권한이 필요합니다')
      expect(importButton().getAttribute('aria-describedby')).toBe('dfc-import-tip')
      return
    }
    expect(importButton().classList.contains('is-on')).toBe(true)
    expect(hint()).toBe('원격 브랜치입니다. 가져온 뒤에 플로우를 만들 수 있습니다.')
    importButton().click()
    await settle()
    expect(importButton().getAttribute('aria-label')).toBe('가져오는 중')
    expect(importButton().classList.contains('is-busy')).toBe(true)
    expect(el('base').textContent?.trim()).toBe('origin/feature/remote')
    imported = true
    finish.release(apiFake.ok({}))
    await settle(3)
    expect(importRequests().map((request) => request.body)).toEqual([{ name: 'feature/remote' }])
    expect(importRequests().map((request) => request.path)).toEqual(['/api/v1/projects/p/git/branches/import'])
    expect(el<HTMLButtonElement>('base').value).toBe('feature/remote')
    expect(el('base').textContent?.trim()).toBe('feature/remote')
    expect(hint()).toBe('가져왔습니다.')
    expect(el('base-hint').classList.contains('is-ok')).toBe(true)
    expect(importButton().disabled).toBe(true)
    expect(importButton().getAttribute('aria-label')).toBe('가져오기')
    expect(disabled()).toBe(false)
  })

  it.each([
    [{ detail: { code: 'branch_name_exists', message: 'local branch already exists' } }, '같은 이름의 로컬 브랜치(feature/remote)가 이미 있어 가져오지 않았습니다.'],
    [{ detail: { code: 'branch_name_reserved_namespace', message: 'fg/ is reserved' } }, 'fg/ 로 시작하는 이름은 FlowGate 전용이라 가져올 수 없습니다.'],
    [{ detail: { code: 'branch_import_failed', message: 'Could not fetch the remote branch' } }, '원격 브랜치를 가져오지 못했습니다. 원격 연결을 확인하세요.'],
  ])('shows one localized line when import fails, never the server words', async (body, text) => {
    apiFake.on(OPTIONS_ROUTE, remoteOptions(true, () => false))
    apiFake.on(IMPORT_ROUTE, httpError(409, body))
    await openDialog()
    await settle()
    await input('base', 'feature/remote')
    importButton().click()
    await settle()
    expect(hint()).toBe(text)
    expect(el('base-hint').classList.contains('is-error')).toBe(true)
    expect(document.querySelector('.dfm-create-dialog')!.textContent).not.toContain('Could not')
    expect(importButton().disabled).toBe(false)
    expect(el<HTMLButtonElement>('base').value).toBe('feature/remote')
    expect(disabled()).toBe(true)
  })

  it('opens with the keyboard, moves with arrows and closes on Escape without closing the dialog', async () => {
    apiFake.on(OPTIONS_ROUTE, remoteOptions(true, () => false))
    const w = await openDialog()
    await settle()
    const key = (k: string) => el('base').dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))
    key('ArrowDown')
    await settle()
    expect(el('base').getAttribute('aria-activedescendant')).toBe('dfc-base-opt-0')
    key('ArrowDown')
    await settle()
    expect(el('base').getAttribute('aria-activedescendant')).toBe('dfc-base-opt-1')
    key('Escape')
    await settle()
    expect(el('base-list')).toBeNull()
    expect(w.emitted('close')).toBeUndefined()
    key('Enter')
    key('ArrowDown')
    key('Enter')
    await settle()
    expect(el<HTMLButtonElement>('base').value).toBe('feature/remote')
  })
})

describe('creation states and independent reads', () => {
  it('blocks unknown and loading, and enables branch selection before the tree completes', async () => {
    const choices = apiFake.hold()
    const tree = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, choices.reply)
    apiFake.on(TREE_ROUTE, tree.reply)
    await openDialog()
    await settle()
    expect(apiFake.requests).toHaveLength(2)
    expect(disabled()).toBe(true)
    await input('title', 'Flow')
    el('submit').click()
    await settle()
    expect(createRequests()).toEqual([])
    choices.release(apiFake.ok(branchOptions()))
    await settle()
    expect(el<HTMLButtonElement>('base').disabled).toBe(false)
    expect(el<HTMLSelectElement>('group').disabled).toBe(true)
    await input('base', 'feature')
    tree.release(apiFake.ok(projectTree('p')))
    await settle()
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ work_base_ref: 'feature', title: 'Flow', module: 'm' })])
  })

  it('keeps the selector visible for unknown/error; hides it only after explicit disabled', async () => {
    const choices = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, choices.reply)
    const w = await openDialog({ projectId: null })
    expect(disabled()).toBe(true)
    expect(el('base-field')).not.toBeNull()
    await w.setProps({ projectId: 'p' })
    choices.release(serverError())
    await settle(3)
    expect(el('base-error').textContent).toContain('베이스 브랜치를 불러오지 못했습니다.')
    expect(disabled()).toBe(true)
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions([], null, false)))
    await click('base-retry')
    expect(el('base-field')).toBeNull()
    await input('title', 'No Git')
    await click('submit')
    expect(createRequests()[0]).not.toHaveProperty('work_base_ref')
  })

  it.each([
    ['the repository is not fetched', httpError(409, { ok: false, error: { code: 'group_work_base_checkout_unavailable', message: 'no checkout', details: { base_branch: 'main' } } })],
    ['the repository is broken', httpError(500, { ok: false, error: { code: 'git_error', message: 'bad object', details: { base_branch: 'main' } } })],
    ['the repository has no branch', apiFake.ok(branchOptions([], 'main'))],
  ])('starts from the project base with nothing to choose or import when %s', async (_case, reply) => {
    apiFake.on(OPTIONS_ROUTE, reply)
    await openDialog()
    await settle()
    expect(el<HTMLButtonElement>('base').value).toBe('main')
    expect(el('base-tag').textContent).toBe('프로젝트 기본')
    expect(el<HTMLButtonElement>('base').disabled).toBe(true)
    expect(el('base-error')).toBeNull()
    expect(document.querySelector('[data-test="designer-flow-import-branch"]')).toBeNull()
    expect(disabled()).toBe(false)
    await click('submit')
    expect(createRequests()).toHaveLength(1)
    expect(createRequests()[0]).not.toHaveProperty('work_base_ref')
  })

  it('goes back to the branch list when a retry reads it', async () => {
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions([], 'main')))
    await openDialog()
    await settle()
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions()))
    await click('base-retry')
    expect(el('base-retry')).toBeNull()
    expect(el<HTMLButtonElement>('base').disabled).toBe(false)
    expect(el<HTMLButtonElement>('base').value).toBe('main')
  })

  it.each([null, 'deleted'])('does not choose a missing default (%s)', async (base) => {
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions(['feature'], base)))
    await openDialog()
    await settle()
    await input('title', 'Flow')
    expect(disabled()).toBe(true)
    expect(el<HTMLButtonElement>('base').value).toBe('')
    await input('base', 'feature')
    expect(disabled()).toBe(false)
  })

  it('preserves input through a failed refresh and icon retry; requires selection after removal', async () => {
    await openDialog()
    await settle()
    await input('title', 'Keep me')
    await input('base', 'feature')
    expect(el('base-retry')).toBeNull()
    apiFake.on(OPTIONS_ROUTE, serverError('temporary lookup failure'))
    // A permission refresh revalidates options; ready state has no retry button.
    account()
    await settle(3)
    expect(el('base-error')).not.toBeNull()
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions()))
    await click('base-retry')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(el<HTMLInputElement>('title').value).toBe('Keep me')
    expect(el<HTMLSelectElement>('group').value).toBe('module:p:m')
    expect(el('base-retry')).toBeNull()
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions(['main'])))
    account()
    await settle(3)
    expect(el<HTMLButtonElement>('base').value).toBe('')
    expect(disabled()).toBe(true)
  })

  it('limits rapid submits to one and never replaces a rejected ref with the default', async () => {
    const submit = apiFake.hold()
    apiFake.on(CREATE_ROUTE, submit.reply)
    await openDialog()
    await settle()
    await input('title', 'Flow')
    await input('base', 'feature')
    el('submit').click(); el('submit').click()
    await settle()
    expect(createRequests()).toHaveLength(1)
    submit.release(httpError(409, { detail: { code: 'group_work_base_internal', message: 'Owned branch' } }))
    await settle(3)
    expect(el('error')).not.toBeNull()
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(createRequests()).toHaveLength(1)
  })

  it('ignores a previous project response and uses the new Project default branch on switch', async () => {
    const slow = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, (request) => request.path.includes('/p/') ? slow.reply : apiFake.ok(branchOptions(['other'], 'other')))
    const w = await openDialog()
    await w.setProps({ projectId: 'q' })
    await settle(3)
    slow.release(apiFake.ok(branchOptions()))
    await settle(3)
    expect(el<HTMLButtonElement>('base').value).toBe('other')
    expect(el<HTMLSelectElement>('group').value).toBe('module:q:m')
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions(['other', 'main'], 'main')))
    await w.setProps({ projectId: 'r' })
    await settle(3)
    // F150: even if the old branch exists in r, its own default is selected.
    expect(el<HTMLButtonElement>('base').value).toBe('main')
  })

  it('close/reopen ignores old create success/error and refreshes options for the new session', async () => {
    const pending = apiFake.hold()
    apiFake.on(CREATE_ROUTE, pending.reply)
    const w = await openDialog()
    await settle()
    await input('title', 'Old')
    await click('submit')
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    await settle(3)
    pending.release(apiFake.ok({ group_id: 'old' }))
    await settle(3)
    expect(w.emitted('created')).toBeUndefined()
    expect(el<HTMLInputElement>('title').value).toBe('새 플로우')
    expect(optionReads()).toHaveLength(2)
  })

  it('a closed session never applies its delayed options or tree error', async () => {
    const choices = apiFake.hold()
    const tree = apiFake.hold()
    apiFake.on(OPTIONS_ROUTE, choices.reply)
    apiFake.on(TREE_ROUTE, tree.reply)
    const w = await openDialog()
    await w.setProps({ open: false })
    choices.release(apiFake.ok(branchOptions()))
    tree.release(serverError('old tree error'))
    await settle(3)
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions(['new'], 'new')))
    apiFake.on(TREE_ROUTE, apiFake.ok(projectTree('p')))
    await w.setProps({ open: true })
    await settle(3)
    expect(el<HTMLButtonElement>('base').value).toBe('new')
    expect(el('error')).toBeNull()
  })

  it.each(['en', 'ja'] as const)('renders the added branch keys in %s', async (locale) => {
    await openDialog({}, locale)
    await settle()
    expect(el('base-field').textContent).toContain(locale === 'en' ? 'Base branch' : 'ベースブランチ')
  })
})
