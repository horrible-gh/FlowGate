import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import { announceAuthSessionEnded } from '@shared/authSessionSignal'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { waitUntil } from '@testkit/time/waitUntil'
import { PROJECT_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { callOf, signIn, writeLog } from '@testkit/seed/features/settings/settingsReplies'
import { GIT, SAVE_SETTINGS, SETTINGS, projectState, resetProjectState, seedProjectSettingsAccess, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// The commit message card of Project > Git: the default format or the project's own style. It is read and saved apart
// from the Git connection, always for the project it was opened for.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }
const STYLE = '한국어로 쓴다\n본문은 목록으로'
const URL_OF = (id: string) => `/settings/project/${id}/git`

let shown: VueWrapper | null = null

async function open(id: string): Promise<VueWrapper> {
  shown?.unmount()
  window.history.replaceState({}, '', `/app${URL_OF(id)}`)
  await router.replace(URL_OF(id))
  shown = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return shown
}

const byId = (w: VueWrapper, id: string) => w.find(`[data-testid="${id}"]`)
const waitFor = (w: VueWrapper, id: string) => waitUntil(() => byId(w, id).exists())
const mode = (w: VueWrapper) => (byId(w, 'commit-message-mode').element as HTMLSelectElement).value
const box = (w: VueWrapper) => (byId(w, 'commit-message-style').element as HTMLTextAreaElement).value
const saves = () => apiFake.requests.filter((request) => request.method === 'PATCH').map((request) => [callOf(request), request.body])

async function openCard(id: string): Promise<VueWrapper> {
  const w = await open(id)
  await waitFor(w, 'commit-message-mode')
  return w
}

/** Types into the box and stays in it (`setValue` would also send the `change` of leaving it). */
async function type(w: VueWrapper, text: string): Promise<void> {
  ;(byId(w, 'commit-message-style').element as HTMLTextAreaElement).value = text
  await byId(w, 'commit-message-style').trigger('input')
}

async function write(w: VueWrapper, text: string): Promise<void> {
  await type(w, text)
  await byId(w, 'commit-message-style').trigger('change')
  await byId(w, 'commit-message-style').trigger('blur')
  await flushPromises()
}

async function moveTo(w: VueWrapper, id: string): Promise<void> {
  await byId(w, 'project-select').setValue(id)
  await waitUntil(() => router.currentRoute.value.path === URL_OF(id) && byId(w, 'git-repo-url').exists())
  await waitFor(w, 'commit-message-mode')
}

const values = (mode: string, style: string) => ({ commit_message_mode: mode, commit_message_style: style })

/** The first saves of p1 wait, each for its own hold; the ones after them reach the server. */
function holdSaves(count: number): Hold[] {
  const holds = Array.from({ length: count }, () => apiFake.hold())
  apiFake.on(SAVE_SETTINGS('p1'), ...holds.map((hold) => hold.reply), (request) => {
    projectState.styles.p1 = { ...values('default', ''), ...projectState.styles.p1, ...(request.body as object) }
    return apiFake.ok(projectState.styles.p1)
  })
  return holds
}

/** Presses Reload while the answer of the card's read is held; its later reads get what the server has. */
async function reloadHeld(w: VueWrapper): Promise<Hold> {
  const hold = apiFake.hold()
  apiFake.on(SETTINGS('p1'), hold.reply, () => apiFake.ok(projectState.styles.p1))
  await byId(w, 'git-refresh').trigger('click')
  await waitFor(w, 'git-repo-url')
  return hold
}

/** The save of 'A' is out, the one of 'B' waits for it, and 'A' is typed once more and still in the box. */
async function typeFirstTextAgain(): Promise<{ w: VueWrapper; holds: Hold[] }> {
  projectState.styles.p1 = values('custom', STYLE)
  const holds = holdSaves(2)
  const w = await openCard('p1')
  await write(w, 'A')
  await write(w, 'B')
  await type(w, 'A')
  return { w, holds }
}

/** Leaves p1 with the save of 'first' still out and the one of 'second' waiting for it. */
async function leaveWithOneWaiting(): Promise<Hold> {
  projectState.styles.p1 = values('custom', STYLE)
  const [hold] = holdSaves(1)
  const w = await openCard('p1')
  await write(w, 'first')
  await type(w, 'second')
  await moveTo(w, 'p3')
  expect(saves()).toEqual([[SAVE_SETTINGS('p1'), { commit_message_style: 'first' }]])
  return hold
}

/** The text is back in the box of p1, and is saved from there. */
async function saveKeptText(w: VueWrapper, text: string): Promise<void> {
  expect(box(w)).toBe(text)
  serveProjects(true)
  await write(w, text)
  expect(projectState.styles.p1.commit_message_style).toBe(text)
}

const firstSaved = () => apiFake.ok({ commit_message_mode: 'custom', commit_message_style: 'first' })

beforeEach(async () => {
  shown?.unmount()
  shown = null
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-projects-commit-message')
  resetProjectState()
  serveProjects(true)
  await seedProjectSettingsAccess(ADMIN)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('the commit message card', () => {
  it('starts on the default below the connection; the choice is saved at once, the text when the box is left', async () => {
    const w = await openCard('p1')
    expect(w.findAll('[data-panel="project-git"] [data-card]').map((card) => card.attributes('data-card'))).toEqual(['project-git', 'project-commit-message'])
    expect(byId(w, 'commit-message-mode').findAll('option').map((option) => option.text())).toEqual(['기본 · type(scope): summary', '사용자 입력'])
    expect(mode(w)).toBe('default')
    expect(byId(w, 'commit-message-style').exists()).toBe(false)

    await byId(w, 'commit-message-mode').setValue('custom')
    await flushPromises()
    expect(byId(w, 'commit-message-style').attributes('placeholder')).toBe('예: 한글로, [기능] 내용')
    await type(w, STYLE)
    expect(saves()).toEqual([[SAVE_SETTINGS('p1'), { commit_message_mode: 'custom' }]])
    await write(w, STYLE)
    expect(saves().slice(1)).toEqual([[SAVE_SETTINGS('p1'), { commit_message_style: STYLE }]])

    const again = await openCard('p1')
    expect([mode(again), box(again)]).toEqual(['custom', STYLE])
  })

  it('keeps the text while the default is chosen', async () => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    const w = await openCard('p1')
    await byId(w, 'commit-message-mode').setValue('default')
    await flushPromises()
    expect(byId(w, 'commit-message-style').exists()).toBe(false)
    await byId(w, 'commit-message-mode').setValue('custom')
    await flushPromises()
    expect(box(w)).toBe(STYLE)
    expect(saves().map(([, body]) => body)).toEqual([{ commit_message_mode: 'default' }, { commit_message_mode: 'custom' }])
  })

  it('says a text over the limit is too long and does not send it; it is still there after another project', async () => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    const w = await openCard('p1')
    await write(w, '𠮷'.repeat(1001))
    expect(byId(w, 'commit-message-too-long').text()).toBe('1,000자까지 입력할 수 있습니다')
    await moveTo(w, 'p3')
    await moveTo(w, 'p1')
    expect(box(w)).toBe('𠮷'.repeat(1001))
    expect(writeLog()).toEqual([])

    await write(w, '𠮷'.repeat(1000))
    expect(byId(w, 'commit-message-too-long').exists()).toBe(false)
    expect(saves()).toEqual([[SAVE_SETTINGS('p1'), { commit_message_style: '𠮷'.repeat(1000) }]])
  })

  it('shows the saved values again and says so when a save fails', async () => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    projectState.fail[SAVE_SETTINGS('p1')] = 500
    const w = await openCard('p1')
    await write(w, 'other')
    expect(box(w)).toBe(STYLE)
    expect(w.findAll('.ui-toast-host .ui-toast')).toHaveLength(1)
    await byId(w, 'commit-message-mode').setValue('default')
    await flushPromises()
    expect(mode(w)).toBe('custom')
    expect(w.findAll('.ui-toast-host .ui-toast')).toHaveLength(2)
  })

  it('saves text still in the box to its own project when another project is opened', async () => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    projectState.styles.p3 = { commit_message_mode: 'custom', commit_message_style: 'of p3' }
    const w = await openCard('p1')
    await type(w, 'typed last')
    await moveTo(w, 'p3')
    expect(box(w)).toBe('of p3')
    expect(saves()).toEqual([[SAVE_SETTINGS('p1'), { commit_message_style: 'typed last' }]])
    await moveTo(w, 'p1')
    expect(box(w)).toBe('typed last')
  })

  it('text refused after leaving is back in the box the next time, and goes to the server then', async () => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    projectState.fail[SAVE_SETTINGS('p1')] = 500
    const w = await openCard('p1')
    await type(w, 'typed last')
    await moveTo(w, 'p3')
    expect(projectState.styles.p1.commit_message_style).toBe(STYLE)
    projectState.fail = {}
    await moveTo(w, 'p1')
    expect(box(w)).toBe('typed last')
    await write(w, 'typed last')
    expect(projectState.styles.p1.commit_message_style).toBe('typed last')
  })

  it.each([['left in the box', type], ['on its way already', write]])('text %s is back when its save fails only after the return', async (_, enter) => {
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    const hold = apiFake.hold()
    apiFake.on(SAVE_SETTINGS('p1'), hold.reply)
    const w = await openCard('p1')
    await enter(w, 'typed last')
    await moveTo(w, 'p3')
    await byId(w, 'project-select').setValue('p1')
    await waitFor(w, 'commit-message-loading')
    await flushPromises()
    expect(apiFake.requests.filter((request) => callOf(request) === SETTINGS('p1'))).toHaveLength(1)
    hold.release(serverError('down'))
    await waitFor(w, 'commit-message-mode')
    await saveKeptText(w, 'typed last')
  })

  it('an earlier text that fails late does not come back over the later one', async () => {
    const hold = await leaveWithOneWaiting()
    hold.release(serverError('down'))
    await waitUntil(() => projectState.styles.p1.commit_message_style === 'second')
    expect(box(await openCard('p1'))).toBe('second')
  })

  it('a waiting save still goes out after a move to another project', async () => {
    const hold = await leaveWithOneWaiting()
    hold.release(firstSaved())
    await waitUntil(() => saves().length === 2)
    expect(saves()[1]).toEqual([SAVE_SETTINGS('p1'), { commit_message_style: 'second' }])
  })

  it('a waiting save is not sent for the next person; its text is there only for the one who typed it', async () => {
    const hold = await leaveWithOneWaiting()
    signIn('token-of-another')
    await seedProjectSettingsAccess({ ...ADMIN, username: 'another' })
    hold.release(firstSaved())
    await flushPromises()
    expect(box(await openCard('p1'))).toBe(STYLE)
    expect(saves()).toHaveLength(1)
    await seedProjectSettingsAccess(ADMIN)
    await saveKeptText(await openCard('p1'), 'second')
  })

  it('a waiting save is not sent after the session ended, for the same person either', async () => {
    const hold = await leaveWithOneWaiting()
    announceAuthSessionEnded()
    hold.release(firstSaved())
    await flushPromises()
    const w = await openCard('p1')
    expect(saves()).toHaveLength(1)
    await saveKeptText(w, 'second')
  })

  it.each([['the old values', apiFake.ok(values('default', ''))], ['an error', serverError('down')]])('a reload answered with %s after a later save does not undo it, and reads again', async (_, late) => {
    const w = await openCard('p1')
    const hold = await reloadHeld(w)
    await byId(w, 'commit-message-mode').setValue('custom')
    await flushPromises()
    expect(projectState.styles.p1.commit_message_mode).toBe('custom')
    projectState.styles.p1 = values('custom', 'of another person')
    hold.release(late)
    await flushPromises()
    expect(byId(w, 'commit-message-error').exists()).toBe(false)
    expect(mode(w)).toBe('custom')
    await waitUntil(() => box(w) === 'of another person')
  })

  it('of two reloads with a save between them the later one counts, and the late answer of the first reads nothing again', async () => {
    const w = await openCard('p1')
    const hold = await reloadHeld(w)
    await byId(w, 'commit-message-mode').setValue('custom')
    await flushPromises()
    projectState.styles.p1 = values('custom', 'newer')
    await byId(w, 'git-refresh').trigger('click')
    await flushPromises()
    const shownBefore = box(w)
    hold.release(apiFake.ok(values('default', '')))
    await flushPromises()
    expect(shownBefore).toBe('newer')
    expect(mode(w)).toBe('custom')
    expect(box(w)).toBe('newer')
    expect(apiFake.requests.filter((request) => callOf(request) === SETTINGS('p1'))).toHaveLength(3)
  })

  it('the answer of a first save leaves the same text typed again in the box, and leaving saves it last', async () => {
    const { w, holds } = await typeFirstTextAgain()
    holds[0].release(apiFake.ok(values('custom', 'A')))
    await waitUntil(() => saves().length === 2)
    await flushPromises()
    await moveTo(w, 'p3')
    holds[1].release(apiFake.ok(values('custom', 'B')))
    await waitUntil(() => saves().length === 3)
    expect(saves().map(([, body]) => body)).toEqual(['A', 'B', 'A'].map((text) => ({ commit_message_style: text })))
    await moveTo(w, 'p1')
    expect(box(w)).toBe('A')
    expect(projectState.styles.p1.commit_message_style).toBe('A')
  })

  it('a first save refused after leaving keeps no text when the same text was saved last', async () => {
    const { w, holds } = await typeFirstTextAgain()
    await moveTo(w, 'p3')
    holds[0].release(serverError('down'))
    holds[1].release(apiFake.ok(values('custom', 'B')))
    await waitUntil(() => projectState.styles.p1.commit_message_style === 'A')
    projectState.styles.p1 = values('custom', 'of another person')
    await moveTo(w, 'p1')
    expect(box(w)).toBe('of another person')
  })

  it('the last choice stays shown while the saves of the earlier ones are answered', async () => {
    const holds = holdSaves(3)
    const w = await openCard('p1')
    for (const value of ['custom', 'default', 'custom']) await byId(w, 'commit-message-mode').setValue(value)
    holds[0].release(apiFake.ok(values('custom', '')))
    await waitUntil(() => saves().length === 2)
    holds[1].release(apiFake.ok(values('default', '')))
    await waitUntil(() => saves().length === 3)
    await flushPromises()
    expect(mode(w)).toBe('custom')
    holds[2].release(apiFake.ok(values('custom', '')))
    await flushPromises()
    expect(mode(w)).toBe('custom')
  })

  it('drops the late answer of an earlier project', async () => {
    const hold = apiFake.hold()
    apiFake.on(SETTINGS('p1'), hold.reply)
    const w = await open('p1')
    await waitFor(w, 'commit-message-loading')
    await moveTo(w, 'p3')
    hold.release(apiFake.ok({ project_id: 'p1', commit_message_mode: 'custom', commit_message_style: 'of p1' }))
    await flushPromises()
    expect(mode(w)).toBe('default')
    expect(w.html()).not.toContain('of p1')
  })

  it('is there without a Git connection and when the connection cannot be read', async () => {
    let w = await openCard('p2')
    await waitFor(w, 'git-unconfigured')
    expect(mode(w)).toBe('default')
    projectState.fail[GIT('p1')] = 500
    w = await openCard('p1')
    await waitFor(w, 'git-error')
    await byId(w, 'commit-message-mode').setValue('custom')
    await flushPromises()
    expect(projectState.styles.p1?.commit_message_mode).toBe('custom')
  })

  it('its own failure leaves the connection shown, and its retry reads it again', async () => {
    projectState.fail[SETTINGS('p1')] = 403
    const w = await open('p1')
    await waitFor(w, 'commit-message-error')
    expect(byId(w, 'commit-message-error').text()).toContain('이 프로젝트의 커밋 메시지 설정을 볼 권한이 없습니다.')
    expect(byId(w, 'git-repo-url').exists()).toBe(true)
    projectState.fail = {}
    await byId(w, 'commit-message-retry').trigger('click')
    await waitFor(w, 'commit-message-mode')
    expect(byId(w, 'commit-message-error').exists()).toBe(false)
  })

  it('shows the values only to a person who may not edit the project settings', async () => {
    projectState.capRows = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_viewer', { 'project.settings.edit': { reason: 'role_limit' } }) }]
    await seedProjectSettingsAccess(ADMIN)
    projectState.styles.p1 = { commit_message_mode: 'custom', commit_message_style: STYLE }
    const w = await open('p1')
    await waitFor(w, 'commit-message-mode-text')
    expect(byId(w, 'commit-message-mode-text').text()).toBe('사용자 입력')
    expect(byId(w, 'commit-message-style-text').element.textContent).toBe(STYLE)
    expect(w.get('[data-card="project-commit-message"]').findAll('select, textarea, input')).toHaveLength(0)
  })
})
