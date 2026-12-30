// The commit message row at the end of the Conversation tab of the settings window: the default format or the style of
// the chat's project. It is read and saved through the project settings, always for the project it was opened for.
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { mountPanel, PANEL_PROJECT } from '@testkit/seed/features/conversation/panelMount'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { grantProject, PROJECT_ACTIONS, resetCapabilities, serveSeededUserRefresh, setCurrentUserWithCaps, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const STYLE = '한국어로 쓴다\n본문은 목록으로'
const values = (mode: string, style: string) => ({ commit_message_mode: mode, commit_message_style: style })

/** What the server holds, by project. */
let stored: Record<string, ReturnType<typeof values>> = {}
const projectOf = (path: string) => path.split('/')[4]!

function serveStyles(): void {
  const answer = (id: string) => apiFake.ok({ project_id: id, digits_group: 4, ...(stored[id] ?? values('default', '')) })
  apiFake.on('GET /api/v1/projects/:id/settings', (request) => answer(projectOf(request.path)))
  apiFake.on('PATCH /api/v1/projects/:id/settings', (request) => {
    const id = projectOf(request.path)
    stored[id] = { ...(stored[id] ?? values('default', '')), ...(request.body as object) }
    return answer(id)
  })
}

const row = (w: VueWrapper) => w.find('[data-test="conv-setting-commit-style-row"]')
const mode = (w: VueWrapper) => w.find('[data-test="conv-setting-commit-mode"]')
const box = (w: VueWrapper) => w.find('[data-test="conv-setting-commit-style"]')
const chosen = (w: VueWrapper) => (mode(w).element as HTMLSelectElement).value
const text = (w: VueWrapper) => (box(w).element as HTMLTextAreaElement).value
const shows = (w: VueWrapper, id: string) => w.find(`[data-test="conv-setting-commit-${id}"]`).exists()
const saves = () => apiFake.requests.filter((r) => r.method === 'PATCH').map((r) => [projectOf(r.path), r.body])
const press = (w: VueWrapper) => w.get('[data-test="conv-settings-btn"]').trigger('click')

async function openWindow(projectId: string | null = 'p1'): Promise<VueWrapper> {
  const w = await mountSettings({ projectId })
  await press(w)
  await settle(2)
  return w
}

async function pick(w: VueWrapper, value: string): Promise<void> {
  await mode(w).setValue(value)
  await settle(2)
}

/** Types into the box and stays in it (`setValue` would also send the `change` of leaving it). */
async function type(w: VueWrapper, value: string): Promise<void> {
  ;(box(w).element as HTMLTextAreaElement).value = value
  await box(w).trigger('input')
}

/** Types into the box and leaves it. */
async function write(w: VueWrapper, value: string): Promise<void> {
  await type(w, value)
  await box(w).trigger('change')
  await box(w).trigger('blur')
  await settle(2)
}

/** The next save waits; the ones after it reach the server. */
function holdSave(): Hold {
  const hold = apiFake.hold()
  apiFake.on('PATCH /api/v1/projects/:id/settings', hold.reply, (request) => {
    const id = projectOf(request.path)
    stored[id] = { ...stored[id]!, ...(request.body as object) }
    return apiFake.ok(stored[id])
  })
  return hold
}

const signIn = (username: string) => setCurrentUserWithCaps({ username, email: null, isAdmin: false })

/** The person's permissions on every project, now and whenever the app asks for them again. */
function allow(refused: Record<string, { reason: string }> = {}): void {
  for (const id of ['p1', 'p3']) grantProject(id, 'role_admin', refused)
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin', refused) }))
}

beforeEach(() => {
  stored = {}
  resetCapabilities()
  signIn('first-person')
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  allow()
  serveAiPrefs()
  serveStyles()
})

describe('commit message row', () => {
  it('is the last row of the Conversation tab and starts on the default with no box', async () => {
    const w = await openWindow()
    const rows = w.findAll('[data-test="conv-chat-settings"] > *')
    expect(rows[rows.length - 1]!.attributes('data-test')).toBe('conv-setting-commit-style-row')
    expect(row(w).find('span').text()).toBe('커밋 메시지')
    expect(row(w).findAll('option').map((option) => option.text())).toEqual(['기본 · type(scope): summary', '사용자 입력'])
    expect(chosen(w)).toBe('default')
    expect(box(w).exists()).toBe(false)
  })

  it('is not drawn without a project', async () => {
    expect(row(await openWindow(null)).exists()).toBe(false)
  })

  it('saves the choice at once and the text when the box is left, to the project and not with my chat settings', async () => {
    const w = await openWindow()
    await pick(w, 'custom')
    expect(box(w).attributes('placeholder')).toBe('예: 한글로, [기능] 내용')
    await type(w, STYLE)
    expect(saves()).toEqual([['p1', { commit_message_mode: 'custom' }]])
    await write(w, STYLE)
    expect(saves().slice(1)).toEqual([['p1', { commit_message_style: STYLE }]])
    expect(w.emitted('save')).toBeUndefined()
    await press(w)
    await press(w)
    await settle(2)
    expect([chosen(w), text(w)]).toEqual(['custom', STYLE])
  })

  it('keeps the text while the default is chosen', async () => {
    stored.p1 = values('custom', STYLE)
    const w = await openWindow()
    await pick(w, 'default')
    expect(box(w).exists()).toBe(false)
    await pick(w, 'custom')
    expect(text(w)).toBe(STYLE)
    expect(saves().map(([, body]) => body)).toEqual([{ commit_message_mode: 'default' }, { commit_message_mode: 'custom' }])
  })

  it('says a text over the limit is too long and does not send it; it is still there when the window opens again', async () => {
    stored.p1 = values('custom', STYLE)
    const w = await openWindow()
    await write(w, '𠮷'.repeat(1001))
    expect(w.get('[data-test="conv-setting-commit-style-error"]').text()).toBe('1,000자까지 입력할 수 있습니다')
    await press(w)
    await press(w)
    await settle(2)
    expect(text(w)).toBe('𠮷'.repeat(1001))
    expect(saves()).toEqual([])
    await write(w, '𠮷'.repeat(1000))
    expect(shows(w, 'style-error')).toBe(false)
    expect(saves()).toEqual([['p1', { commit_message_style: '𠮷'.repeat(1000) }]])
  })

  it('shows the saved values again and says so when a save fails', async () => {
    stored.p1 = values('custom', STYLE)
    apiFake.on('PATCH /api/v1/projects/:id/settings', serverError('down'))
    const w = await openWindow()
    await write(w, 'other')
    expect(text(w)).toBe(STYLE)
    expect(shows(w, 'save-error')).toBe(true)
    await pick(w, 'default')
    expect(chosen(w)).toBe('custom')
    serveStyles()
    await write(w, 'other')
    expect(shows(w, 'save-error')).toBe(false)
    expect(stored.p1).toEqual(values('custom', 'other'))
  })

  it('saves text still in the box when the window closes, and to its own project when the chat moves to another', async () => {
    stored = { p1: values('custom', STYLE), p3: values('custom', 'of p3') }
    const w = await openWindow()
    await type(w, 'typed last')
    await w.get('[data-test="conv-settings-close"]').trigger('click')
    await settle(2)
    expect(saves()).toEqual([['p1', { commit_message_style: 'typed last' }]])
    await press(w)
    await settle(2)
    await type(w, 'before the move')
    await w.setProps({ projectId: 'p3' })
    await settle(2)
    expect(text(w)).toBe('of p3')
    expect(saves().slice(1)).toEqual([['p1', { commit_message_style: 'before the move' }]])
  })

  it('text refused after the window closed is back in the box the next time', async () => {
    stored.p1 = values('custom', STYLE)
    const hold = holdSave()
    const w = await openWindow()
    await type(w, 'typed last')
    await press(w)
    await press(w)
    hold.release(serverError('down'))
    await waitUntil(() => box(w).exists())
    expect(text(w)).toBe('typed last')
    await write(w, 'typed last')
    expect(stored.p1).toEqual(values('custom', 'typed last'))
  })

  it('sends the saves one after another, and the answer to the first leaves the later text in the box', async () => {
    stored.p1 = values('custom', STYLE)
    const hold = holdSave()
    const w = await openWindow()
    await write(w, 'first')
    await write(w, 'second')
    expect(saves()).toHaveLength(1)
    hold.release(apiFake.ok(values('custom', 'first')))
    await waitUntil(() => saves().length === 2)
    expect(text(w)).toBe('second')
    await waitUntil(() => stored.p1!.commit_message_style === 'second')
  })

  it('a waiting save is not sent for the next person', async () => {
    stored.p1 = values('custom', STYLE)
    const hold = holdSave()
    const w = await openWindow()
    await write(w, 'first')
    await write(w, 'second')
    signIn('next-person')
    hold.release(apiFake.ok(values('custom', 'first')))
    await settle(4)
    expect(saves()).toHaveLength(1)
    expect(stored.p1).toEqual(values('custom', STYLE))
  })

  it('cannot be changed until the values are read', async () => {
    const hold = apiFake.hold()
    stored.p1 = values('custom', STYLE)
    apiFake.on('GET /api/v1/projects/:id/settings', hold.reply)
    const w = await openWindow()
    expect(mode(w).attributes('disabled')).toBeDefined()
    expect(box(w).exists()).toBe(false)
    hold.release(apiFake.ok(stored.p1))
    await waitUntil(() => box(w).exists())
    expect(mode(w).attributes('disabled')).toBeUndefined()
    expect(text(w)).toBe(STYLE)
  })

  it('says when the values cannot be read, and the retry reads them', async () => {
    apiFake.on('GET /api/v1/projects/:id/settings', httpError(500, { detail: 'down' }))
    const w = await openWindow()
    await waitUntil(() => shows(w, 'load-error'))
    expect(mode(w).attributes('disabled')).toBeDefined()
    serveStyles()
    await w.get('[data-test="conv-setting-commit-retry"]').trigger('click')
    await waitUntil(() => !shows(w, 'load-error') && mode(w).attributes('disabled') === undefined)
    expect(chosen(w)).toBe('default')
  })

  it('shows the values only to a person who may not edit the project settings', async () => {
    allow({ 'project.settings.edit': { reason: 'role_limit' } })
    stored.p1 = values('custom', STYLE)
    const w = await openWindow()
    expect([chosen(w), text(w)]).toEqual(['custom', STYLE])
    expect(mode(w).attributes('disabled')).toBeDefined()
    expect(box(w).attributes('readonly')).toBeDefined()
  })

  it('is not there, and reads nothing, for a person who may not read the project settings', async () => {
    allow({ 'project.settings.read': { reason: 'role_limit' } })
    const w = await openWindow()
    expect(row(w).exists()).toBe(false)
    expect(apiFake.requests.filter((r) => r.path.endsWith('/settings') && r.path.includes('/projects/'))).toEqual([])
  })

  it('is the row of the open chat\'s project in the panel', async () => {
    const { wrapper, find } = await mountPanel()
    serveStyles()
    await find('conv-settings-btn').trigger('click')
    await settle(2)
    await pick(wrapper, 'custom')
    expect(saves()).toEqual([[PANEL_PROJECT, { commit_message_mode: 'custom' }]])
  })
})
