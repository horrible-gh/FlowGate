/** (creation only) and: real dialog/store/adapter, mocked transport. */
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { loadCurrentUser, setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import DesignerFlowCreateDialog from '@/features/designer/fileMenu/DesignerFlowCreateDialog.vue'
import { createFlow, fetchWorkBaseOptions } from '@/features/project/api'

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@shared/api', () => ({
  default: { get, post },
  getRequest: get,
  postRequest: post,
  extractApiErrorMessage: (_error: unknown, fallback: string) => fallback,
}))
registerAppMessages(i18n)
function deferred<T = any>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const options = (names = ['main', 'feature'], base: string | null = 'main', enabled = true) =>
  ({ data: { git_enabled: enabled, base_branch: base, branches: names.map(name => ({ name, is_project_base: name === base })) } })
const tree = (pid: string) => ({ data: { data: { nodes: [
  { id: `project:${pid}`, parent_id: null, node_type: 'project', label: pid },
  { id: `module:${pid}:m`, parent_id: `project:${pid}`, node_type: 'module', label: 'm' },
] } } })
const account = (username = 'alice') => setCurrentUser({ username, email: null, isAdmin: false })
let wrappers: VueWrapper[] = []
let store: ReturnType<typeof useProjectStore>
beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  setActivePinia(createPinia())
  account()
  i18n.global.locale.value = 'ko'
  get.mockReset().mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? tree(url.split('/')[4]) : options())
  post.mockReset().mockResolvedValue({ data: { group_id: 'p.m.1', work_base_ref: 'feature', effective_work_base_ref: 'feature' } })
  store = useProjectStore()
})
afterEach(() => {
  wrappers.forEach(w => w.unmount())
  wrappers = []
  store.$dispose()
  setCurrentUser(null)
  document.body.innerHTML = ''
})
function open(props: Record<string, unknown> = {}) {
  const w = mount(DesignerFlowCreateDialog, { props: { open: true, projectId: 'p', ...props }, global: { plugins: [i18n] }, attachTo: document.body })
  wrappers.push(w)
  return w
}
const el = <T extends HTMLElement = HTMLElement>(name: string) => document.querySelector<T>(`[data-test="designer-flow-create-${name}"]`)!
const disabled = () => el<HTMLButtonElement>('submit').disabled
async function input(name: string, value: string) {
  if (name === 'base') return pickBase(value)
  const node = el<HTMLInputElement>(name)
  node.value = value
  node.dispatchEvent(new Event(name === 'title' ? 'input' : 'change', { bubbles: true }))
  await flushPromises()
}
async function click(name: string) { el(name).click(); await flushPromises() }
/** 0020 mock ①: the base branch is a listbox opened from its trigger, not a native select. */
async function pickBase(value: string) {
  if (!document.querySelector('[data-test="designer-flow-create-base-list"]')) el('base').click()
  await flushPromises()
  document.querySelector<HTMLElement>(`[data-test="designer-flow-create-base-option"][data-value="${value}"]`)!.click()
  await flushPromises()
}
const optionReads = () => get.mock.calls.filter(([url]) => url.endsWith('/git/work-base-options'))

describe('0071 creation names', () => {
  it.each([null, '직접 정한 이름'])('submits the real default or the entered name (%s)', async custom => {
    open()
    await flushPromises()
    expect(el<HTMLInputElement>('title').value).toBe('새 플로우')
    if (custom !== null) await input('title', custom)
    await click('submit')
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ title: custom ?? '새 플로우' }))
  })
})

describe('remote branch import', () => {
  const remoteOptions = (allowed: boolean, imported: () => boolean) => async (url: string) => url.endsWith('/groups/tree') ? tree('p') : {
    data: { git_enabled: true, base_branch: 'main', can_import: allowed, branches: [
      { name: 'main', is_project_base: true, remote_only: false },
      { name: 'feature/remote', is_project_base: false, remote_only: !imported() },
    ] } }
  const importButton = () => document.querySelector<HTMLButtonElement>('[data-test="designer-flow-import-branch"]')!
  const hint = () => el('base-hint').textContent?.trim()

  it.each([true, false])('lists a muted remote branch under its own group and gates import by permission (%s)', async allowed => {
    let imported = false
    const finish = deferred()
    get.mockImplementation(remoteOptions(allowed, () => imported))
    post.mockImplementation(async () => { await finish.promise; imported = true; return { data: {} } })
    open()
    await flushPromises()
    await input('title', 'Flow')
    // [Import] sits beside the field from the start and is off until a remote branch is chosen.
    expect(importButton().disabled).toBe(true)
    expect(importButton().textContent?.trim()).toBe('가져오기')
    el('base').click()
    await flushPromises()
    const list = el('base-list')
    expect(el('base').getAttribute('aria-expanded')).toBe('true')
    expect([...list.children].map(item => item.textContent?.trim())).toEqual(['main', '원격에만 있음', 'origin/feature/remote가져오기 필요'])
    const option = list.querySelector<HTMLElement>('[data-value="feature/remote"]')!
    expect(option.classList.contains('is-remote')).toBe(true)
    expect(option.querySelector('.dfm-remote-badge')?.textContent).toBe('가져오기 필요')
    await input('base', 'feature/remote')
    expect(el('base-list')).toBeNull()
    expect(el('base').value).toBe('feature/remote')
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
    await flushPromises()
    expect(importButton().textContent?.trim()).toBe('가져오는 중')
    expect(importButton().classList.contains('is-busy')).toBe(true)
    expect(el('base').textContent?.trim()).toBe('origin/feature/remote')
    finish.resolve(undefined)
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/api/v1/projects/p/git/branches/import', { name: 'feature/remote' })
    expect(el('base').value).toBe('feature/remote')
    expect(el('base').textContent?.trim()).toBe('feature/remote')
    expect(hint()).toBe('가져왔습니다.')
    expect(el('base-hint').classList.contains('is-ok')).toBe(true)
    expect(importButton().disabled).toBe(true)
    expect(importButton().textContent?.trim()).toBe('가져오기')
    expect(disabled()).toBe(false)
  })

  it.each([
    [{ status: 409, data: { detail: { code: 'branch_name_exists', message: 'local branch already exists' } } }, '같은 이름의 로컬 브랜치(feature/remote)가 이미 있어 가져오지 않았습니다.'],
    [{ status: 409, data: { detail: { code: 'branch_name_reserved_namespace', message: 'fg/ is reserved' } } }, 'fg/ 로 시작하는 이름은 FlowGate 전용이라 가져올 수 없습니다.'],
    [{ status: 409, data: { detail: { code: 'branch_import_failed', message: 'Could not fetch the remote branch' } } }, '원격 브랜치를 가져오지 못했습니다. 원격 연결을 확인하세요.'],
  ])('shows one localized line when import fails, never the server words', async (response, text) => {
    get.mockImplementation(remoteOptions(true, () => false))
    post.mockRejectedValue({ response })
    open()
    await flushPromises()
    await input('base', 'feature/remote')
    importButton().click()
    await flushPromises()
    expect(hint()).toBe(text)
    expect(el('base-hint').classList.contains('is-error')).toBe(true)
    expect(document.querySelector('.dfm-create-dialog')!.textContent).not.toContain('Could not')
    expect(importButton().disabled).toBe(false)
    expect(el('base').value).toBe('feature/remote')
    expect(disabled()).toBe(true)
  })

  it('opens with the keyboard, moves with arrows and closes on Escape without closing the dialog', async () => {
    get.mockImplementation(remoteOptions(true, () => false))
    const w = open()
    await flushPromises()
    const key = (k: string) => el('base').dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))
    key('ArrowDown')
    await flushPromises()
    expect(el('base').getAttribute('aria-activedescendant')).toBe('dfc-base-opt-0')
    key('ArrowDown')
    await flushPromises()
    expect(el('base').getAttribute('aria-activedescendant')).toBe('dfc-base-opt-1')
    key('Escape')
    await flushPromises()
    expect(el('base-list')).toBeNull()
    expect(w.emitted('close')).toBeUndefined()
    key('Enter')
    key('ArrowDown')
    key('Enter')
    await flushPromises()
    expect(el('base').value).toBe('feature/remote')
  })
})

describe('creation states and independent reads', () => {
  it('blocks unknown and loading, and enables branch selection before the tree completes', async () => {
    const c = deferred(), g = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? g.promise : c.promise)
    open()
    expect(get).toHaveBeenCalledTimes(2)
    expect(disabled()).toBe(true)
    await input('title', 'Flow')
    el('submit').click()
    expect(post).not.toHaveBeenCalled()
    c.resolve(options())
    await flushPromises()
    expect(el<HTMLButtonElement>('base').disabled).toBe(false)
    expect(el<HTMLSelectElement>('group').disabled).toBe(true)
    await input('base', 'feature')
    g.resolve(tree('p'))
    await flushPromises()
    await click('submit')
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ work_base_ref: 'feature', title: 'Flow', module: 'm' }))
  })

  it('keeps the selector visible for unknown/error; hides it only after explicit disabled', async () => {
    const c = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree('p')) : c.promise)
    const w = open({ projectId: null })
    expect(disabled()).toBe(true)
    expect(el('base-field')).not.toBeNull()
    await w.setProps({ projectId: 'p' })
    c.reject({ response: { status: 403 } })
    await flushPromises()
    expect(el('base-error').textContent).toContain('베이스 브랜치를 불러오지 못했습니다.')
    expect(disabled()).toBe(true)
    get.mockResolvedValue(options([], null, false))
    await click('base-retry')
    expect(el('base-field')).toBeNull()
    await input('title', 'No Git')
    await click('submit')
    expect(post.mock.calls[0][1]).not.toHaveProperty('work_base_ref')
  })

  it.each([null, 'deleted'])('does not choose a missing default (%s)', async base => {
    get.mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? tree('p') : options(['feature'], base))
    open()
    await flushPromises()
    await input('title', 'Flow')
    expect(disabled()).toBe(true)
    expect(el<HTMLButtonElement>('base').value).toBe('')
    await input('base', 'feature')
    expect(disabled()).toBe(false)
  })

  it('preserves input through a failed refresh and icon retry; requires selection after removal', async () => {
    open()
    await flushPromises()
    await input('title', 'Keep me')
    await input('base', 'feature')
    expect(el('base-retry')).toBeNull()
    get.mockImplementation(async (url: string) => {
      if (url.endsWith('/groups/tree')) return tree('p')
      throw new Error('temporary lookup failure')
    })
    // A permission refresh revalidates options; ready state has no retry button.
    account()
    await flushPromises()
    expect(el('base-error')).not.toBeNull()
    get.mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? tree('p') : options())
    await click('base-retry')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(el<HTMLInputElement>('title').value).toBe('Keep me')
    expect(el<HTMLSelectElement>('group').value).toBe('module:p:m')
    expect(el('base-retry')).toBeNull()
    get.mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? tree('p') : options(['main']))
    account()
    await flushPromises()
    expect(el<HTMLButtonElement>('base').value).toBe('')
    expect(disabled()).toBe(true)
  })

  it('limits rapid submits to one and never replaces a rejected ref with the default', async () => {
    const submit = deferred()
    post.mockReturnValue(submit.promise)
    open()
    await flushPromises()
    await input('title', 'Flow')
    await input('base', 'feature')
    el('submit').click(); el('submit').click()
    expect(post).toHaveBeenCalledTimes(1)
    submit.reject({ response: { status: 409, data: { detail: { code: 'group_work_base_internal', message: 'Owned branch' } } } })
    await flushPromises()
    expect(el('error')).not.toBeNull()
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(post).toHaveBeenCalledTimes(1)
  })

  it('ignores a previous project response and preserves a still-valid selection on project switch', async () => {
    const slow = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree(url.split('/')[4])) : url.includes('/p/') ? slow.promise : Promise.resolve(options(['other'], 'other')))
    const w = open()
    await w.setProps({ projectId: 'q' })
    await flushPromises()
    slow.resolve(options())
    await flushPromises()
    expect(el<HTMLButtonElement>('base').value).toBe('other')
    expect(el<HTMLSelectElement>('group').value).toBe('module:q:m')
    get.mockResolvedValue(options(['other', 'main'], 'main'))
    await w.setProps({ projectId: 'r' })
    await flushPromises()
    expect(el<HTMLButtonElement>('base').value).toBe('other')
  })

  it('close/reopen ignores old create success/error and refreshes options for the new session', async () => {
    const pending = deferred()
    post.mockReturnValue(pending.promise)
    const w = open()
    await flushPromises()
    await input('title', 'Old')
    await click('submit')
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    await flushPromises()
    pending.resolve({ data: { group_id: 'old' } })
    await flushPromises()
    expect(w.emitted('created')).toBeUndefined()
    expect(el<HTMLInputElement>('title').value).toBe('새 플로우')
    expect(optionReads()).toHaveLength(2)
  })

  it('a closed session never applies its delayed options or tree error', async () => {
    const c = deferred(), g = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? g.promise : c.promise)
    const w = open()
    await w.setProps({ open: false })
    c.resolve(options())
    g.reject(new Error('old tree error'))
    await flushPromises()
    get.mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? tree('p') : options(['new'], 'new'))
    await w.setProps({ open: true })
    await flushPromises()
    expect(el<HTMLButtonElement>('base').value).toBe('new')
    expect(el('error')).toBeNull()
  })

  it.each(['en', 'ja'])('renders the added branch keys in %s', async locale => {
    i18n.global.locale.value = locale
    open()
    await flushPromises()
    expect(el('base-field').textContent).toContain(locale === 'en' ? 'Base branch' : 'ベースブランチ')
  })
})

describe('T0014 compact dialog and accessible lookup feedback', () => {
  it('uses the shared modal with three labeled fields, branch SVG and only cancel/create in its footer', async () => {
    open()
    await flushPromises()
    const surface = document.querySelector('.dfm-create-dialog')!
    expect(surface.getAttribute('role')).toBe('dialog')
    expect(surface.getAttribute('aria-modal')).toBe('true')
    expect(surface.querySelector('h2')?.textContent).toBe('새 플로우')
    expect([...surface.querySelectorAll('label')].map(label => label.textContent)).toEqual(['그룹', '이름', '베이스 브랜치'])
    expect(surface.querySelector('.dfm-branch-icon')?.getAttribute('aria-hidden')).toBe('true')
    expect(surface.querySelector('.dfm-branch-control .dfm-chevron')).not.toBeNull()
    expect([...surface.querySelectorAll('.dfm-actions button')].map(button => button.textContent?.trim())).toEqual(['취소', '생성'])
    expect(el('base-retry')).toBeNull()
    expect(el('base-loading')).toBeNull()
    expect(surface.textContent).not.toContain('시안 상태')
    expect(surface.querySelector('.demo, .toast, .reopen')).toBeNull()
  })

  it.each([
    ['ko', '브랜치 목록 다시 불러오기', '브랜치 목록 불러오는 중', '베이스 브랜치를 불러오지 못했습니다.'],
    ['en', 'Reload branches', 'Loading branches', 'Could not load base branches.'],
    ['ja', 'ブランチ一覧を再読み込み', 'ブランチ一覧を読み込み中', 'ベースブランチを読み込めませんでした。'],
  ])('shows a localized icon retry and spinner, never raw diagnostics (%s)', async (locale, retry, loading, failure) => {
    i18n.global.locale.value = locale
    const first = deferred(), second = deferred()
    const raw = 'Traceback: C:/private/checkout PermissionError stack details'
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree('p')) : first.promise)
    open()
    await input('title', 'Preserved')
    expect(el('base-loading').getAttribute('role')).toBe('status')
    expect(el('base-loading').getAttribute('aria-label')).toBe(loading)
    expect(el('base-retry')).toBeNull()
    expect(document.querySelector('.dfm-branch-control .dfm-chevron')).toBeNull()
    expect(el('base').closest('.dfm-control')?.getAttribute('aria-busy')).toBe('true')
    document.querySelector('form[data-test="designer-flow-create"]')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    expect(post).not.toHaveBeenCalled()
    first.reject({ response: { status: 500, data: { detail: raw } } })
    await flushPromises()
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
    expect(post).not.toHaveBeenCalled()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree('p')) : second.promise)
    const retryButton = el('base-retry')
    retryButton.click()
    retryButton.click()
    await flushPromises()
    expect(optionReads()).toHaveLength(2)
    expect(el('base-retry')).toBeNull()
    expect(el('base-loading')).not.toBeNull()
    expect(disabled()).toBe(true)
    expect(el<HTMLInputElement>('title').value).toBe('Preserved')
    second.resolve(options())
    await flushPromises()
    expect(el('base-loading')).toBeNull()
    expect(el('base-error')).toBeNull()
    expect(el('base').getAttribute('aria-describedby')).toBeNull()
    expect(el('base').getAttribute('aria-invalid')).toBeNull()
    expect(disabled()).toBe(false)
    await input('base', 'feature')
    await click('submit')
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ title: 'Preserved', work_base_ref: 'feature' }))
  })

  it.each(['ready', 'error', 'moved'])('restores retry focus after %s without stealing another input focus', async outcome => {
    get.mockImplementation(async (url: string) => {
      if (url.endsWith('/groups/tree')) return tree('p')
      throw new Error('temporary failure')
    })
    open()
    await flushPromises()
    const next = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree('p')) : next.promise)
    el('base-retry').focus()
    await click('base-retry')
    if (outcome === 'moved') el('title').focus()
    if (outcome === 'error') next.reject(new Error('still unavailable'))
    else next.resolve(options())
    await flushPromises()
    expect(document.activeElement).toBe(el(outcome === 'moved' ? 'title' : outcome === 'error' ? 'base-retry' : 'base'))
  })

  it('keeps initial focus, Tab wrapping, Escape, close/cancel and focus return', async () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const w = open()
    await flushPromises()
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
    await flushPromises()
    expect(document.activeElement).toBe(opener)
  })

  it('ignores an older project failure without replacing the current branch or feedback', async () => {
    const old = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? Promise.resolve(tree(url.split('/')[4]))
      : url.includes('/p/') ? old.promise : Promise.resolve(options(['other'], 'other')))
    const w = open()
    await w.setProps({ projectId: 'q' })
    await flushPromises()
    old.reject(new Error('old project failed'))
    await flushPromises()
    expect(el<HTMLButtonElement>('base').value).toBe('other')
    expect(el('base-error')).toBeNull()
    expect(el('base-retry')).toBeNull()
    expect(disabled()).toBe(false)
  })
})


describe('v02test.0006 context-menu group selection', () => {
  const groupTree = (pid = 'p') => ({ data: { data: { nodes: [
    { id: `project:${pid}`, parent_id: null, node_type: 'project', label: pid },
    { id: 'G_FALLBACK', parent_id: `project:${pid}`, node_type: 'module', label: 'fallback-module', title: 'Fallback group' },
    { id: 'G_MENU', parent_id: `project:${pid}`, node_type: 'module', label: 'menu-module', title: 'Menu group' },
    { id: 'G_PICKED', parent_id: `project:${pid}`, node_type: 'module', label: 'picked-module', title: 'Picked group' },
  ] } } })
  const selected = () => el<HTMLSelectElement>('group').value
  const treeReads = () => get.mock.calls.filter(([url]) => url.endsWith('/groups/tree'))

  beforeEach(() => {
    get.mockImplementation(async (url: string) => url.endsWith('/groups/tree') ? groupTree(url.split('/')[4]) : options())
  })

  it('uses the calling group when open and groupId are assigned together, including the create payload', async () => {
    const pending = deferred()
    get.mockImplementation((url: string) => url.endsWith('/groups/tree') ? pending.promise : Promise.resolve(options()))
    const create = vi.spyOn(store, 'createFlow')
    const w = open({ open: false, groupId: 'G_FALLBACK' })
    await w.setProps({ open: true, groupId: 'G_MENU' })
    pending.resolve(groupTree())
    await flushPromises()
    expect(selected()).toBe('G_MENU')
    expect(el<HTMLSelectElement>('group').selectedOptions[0].textContent).toBe('Menu group')
    await input('title', 'Menu flow')
    await click('submit')
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ projectId: 'p', moduleName: 'menu-module' }))
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ project_id: 'p', module: 'menu-module' }))
  })

  it.each(['user', 'userStatus'])('preserves a direct group choice through %s refresh and submits its module', async refresh => {
    open({ groupId: 'G_MENU' })
    await flushPromises()
    await input('group', 'G_PICKED')
    await input('title', 'Keep selection')
    await input('base', 'feature')
    if (refresh === 'user') {
      account()
    } else {
      const auth = deferred()
      get.mockImplementation((url: string) => url === '/auth/me' ? auth.promise
        : Promise.resolve(url.endsWith('/groups/tree') ? groupTree(url.split('/')[4]) : options()))
      const pending = loadCurrentUser()
      await flushPromises()
      expect(selected()).toBe('G_PICKED')
      auth.resolve({ data: { username: 'alice', is_admin: false } })
      await pending
    }
    await flushPromises()
    expect(selected()).toBe('G_PICKED')
    expect(el<HTMLInputElement>('title').value).toBe('Keep selection')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    await click('submit')
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ module: 'picked-module', work_base_ref: 'feature' }))
  })

  it('does not overwrite a direct choice when the calling group prop changes', async () => {
    const w = open({ groupId: 'G_MENU' })
    await flushPromises()
    await input('group', 'G_PICKED')
    await w.setProps({ groupId: 'G_FALLBACK' })
    await flushPromises()
    expect(selected()).toBe('G_PICKED')
    expect(treeReads()).toHaveLength(1)
    expect(optionReads()).toHaveLength(1)
  })

  it.each(['G_MENU', 'G_MISSING'])('validates a late calling group (%s) without reloading or resetting other inputs', async groupId => {
    const w = open({ groupId: 'G_FALLBACK' })
    await flushPromises()
    await input('title', 'Preserved title')
    await input('base', 'feature')
    await w.setProps({ groupId })
    await flushPromises()
    expect(selected()).toBe(groupId === 'G_MENU' ? 'G_MENU' : '')
    expect(el<HTMLInputElement>('title').value).toBe('Preserved title')
    expect(el<HTMLButtonElement>('base').value).toBe('feature')
    expect(treeReads()).toHaveLength(1)
    expect(optionReads()).toHaveLength(1)
    await click('submit')
    if (groupId === 'G_MISSING') {
      expect(document.querySelector('#dfc-group-error')).not.toBeNull()
      expect(post).not.toHaveBeenCalled()
    } else {
      expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ module: 'menu-module' }))
    }
  })

  it('leaves a missing calling group empty and blocks creation with the existing group error', async () => {
    open({ groupId: 'G_MISSING' })
    await flushPromises()
    expect(selected()).toBe('')
    await input('title', 'Missing group')
    await click('submit')
    expect(document.querySelector('#dfc-group-error')).not.toBeNull()
    expect(el('group').getAttribute('aria-invalid')).toBe('true')
    expect(post).not.toHaveBeenCalled()
  })

  it.each([null, undefined])('keeps the first-group default when no calling group is supplied (%s)', async groupId => {
    open({ groupId })
    await flushPromises()
    expect(selected()).toBe('G_FALLBACK')
  })

  it('resets direct selection on consecutive opens and cancellation followed by reopen', async () => {
    const w = open({ groupId: 'G_MENU' })
    await flushPromises()
    expect(selected()).toBe('G_MENU')
    await input('group', 'G_PICKED')
    await w.setProps({ open: false })
    await w.setProps({ open: true, groupId: 'G_FALLBACK' })
    await flushPromises()
    expect(selected()).toBe('G_FALLBACK')
    await input('group', 'G_PICKED')
    await click('cancel')
    expect(w.emitted('close')).toHaveLength(1)
    await w.setProps({ open: false })
    await w.setProps({ open: true, groupId: 'G_MENU' })
    await flushPromises()
    expect(selected()).toBe('G_MENU')
  })

  it('resets direct selection on project change and accepts the next calling group', async () => {
    const w = open({ groupId: 'G_MENU' })
    await flushPromises()
    await input('group', 'G_PICKED')
    await w.setProps({ projectId: 'q' })
    await flushPromises()
    expect(selected()).toBe('G_MENU')
    await w.setProps({ groupId: 'G_FALLBACK' })
    await flushPromises()
    expect(selected()).toBe('G_FALLBACK')
    await input('title', 'New project')
    await click('submit')
    expect(post).toHaveBeenCalledWith('/api/v1/groups', expect.objectContaining({ project_id: 'q', module: 'fallback-module' }))
  })
})

describe('option sharing and adapter contract', () => {
  it('coalesces concurrent reads, reuses success, separates projects and force-revalidates', async () => {
    const c = deferred()
    get.mockReturnValue(c.promise)
    const one = store.loadWorkBaseOptions('p'), two = store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(1)
    c.resolve(options())
    expect(await one).toEqual(await two)
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(1)
    await store.loadWorkBaseOptions('q')
    await store.loadWorkBaseOptions('p', { force: true })
    expect(optionReads()).toHaveLength(3)
    expect(localStorage.length).toBe(0)
    expect(sessionStorage.length).toBe(0)
  })

  it('invalidates pending reads without allowing their late success to replace the new cache', async () => {
    const old = deferred(), fresh = deferred()
    get.mockReturnValueOnce(old.promise).mockReturnValueOnce(fresh.promise)
    const a = store.loadWorkBaseOptions('p').catch(() => 'stale')
    store.invalidateWorkBaseOptions('p')
    const b = store.loadWorkBaseOptions('p')
    fresh.resolve(options(['new'], 'new'))
    await b
    old.resolve(options())
    expect(await a).toBe('stale')
    expect((await store.loadWorkBaseOptions('p')).baseBranch).toBe('new')
    expect(optionReads()).toHaveLength(2)
  })

  it('drops pending/cache on logout, account switch and permission refresh', async () => {
    const old = deferred()
    get.mockReturnValueOnce(old.promise).mockResolvedValue(options(['bob'], 'bob'))
    const a = store.loadWorkBaseOptions('p').catch(() => 'stale')
    setCurrentUser(null)
    account('bob')
    await store.loadWorkBaseOptions('p')
    old.resolve(options())
    expect(await a).toBe('stale')
    account('bob') // new auth/me object: permission/admin refresh
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(3)
  })

  it('does not cache errors or accept malformed Git-disabled responses', async () => {
    get.mockRejectedValueOnce({ response: { status: 403 } }).mockResolvedValueOnce({ data: { branches: [] } }).mockResolvedValue(options())
    await expect(store.loadWorkBaseOptions('p')).rejects.toThrow()
    await expect(store.loadWorkBaseOptions('p')).rejects.toThrow()
    expect((await store.loadWorkBaseOptions('p')).gitEnabled).toBe(true)
    expect(optionReads()).toHaveLength(3)
  })

  it('encodes the project, preserves exact selected ref and maps both returned refs', async () => {
    await fetchWorkBaseOptions('p/a')
    expect(get).toHaveBeenCalledWith('/api/v1/projects/p%2Fa/git/work-base-options')
    expect(await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', workBaseRef: 'feature' })).toEqual({
      id: 'p.m.1', title: 'Flow', workBaseRef: 'feature', effectiveWorkBaseRef: 'feature',
    })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'legacy' })
    expect(post.mock.calls[1][1]).not.toHaveProperty('work_base_ref')
  })

  it('invalidates options after successful creation and keeps failed creation cache', async () => {
    await store.loadWorkBaseOptions('p')
    post.mockRejectedValueOnce(new Error('failed'))
    await expect(store.createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })).rejects.toThrow()
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(1)
    await store.createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })
    await store.loadWorkBaseOptions('p')
    expect(optionReads()).toHaveLength(2)
  })
})

describe('F157-2 the requirement card is made by the server on create', () => {
  const groupPosts = () => post.mock.calls.filter(([url]) => url === '/api/v1/groups').map(([, body]) => body)

  it('the dialog given with-requirement (the desktop Shell) sends with_requirement: true', async () => {
    open({ withRequirement: true })
    await flushPromises()
    await click('submit')
    expect(groupPosts()).toEqual([expect.objectContaining({ title: '새 플로우', with_requirement: true })])
  })

  it('the dialog without it (the mobile picker) sends no with_requirement', async () => {
    open()
    await flushPromises()
    await click('submit')
    expect(groupPosts()).toHaveLength(1)
    expect(groupPosts()[0]).not.toHaveProperty('with_requirement')
  })

  it('createFlow sends with_requirement only for withRequirement: true', async () => {
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', withRequirement: true })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow', withRequirement: false })
    await createFlow({ projectId: 'p', moduleName: 'm', title: 'Flow' })
    expect(groupPosts()[0]).toEqual(expect.objectContaining({ with_requirement: true }))
    expect(groupPosts()[1]).not.toHaveProperty('with_requirement')
    expect(groupPosts()[2]).not.toHaveProperty('with_requirement')
  })
})
