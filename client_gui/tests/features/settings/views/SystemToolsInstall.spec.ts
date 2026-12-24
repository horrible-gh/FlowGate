import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { TOOLS_POLL_MS } from '@/features/settings/systemToolsApi'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  PROVIDER_TEST, TOOLS_CANCEL, TOOLS_INSTALL, TOOLS_JOB, TOOLS_REMOVE,
  installed, installedCli, itemWire, jobWire, onSystem, serveTools, toolsWire,
} from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > tool installation: installing with progress and cancel, reinstalling and deleting. What the list shows has a
// spec of its own.

const id = (name: string) => `[data-testid="${name}"]`
const page = new DOMWrapper(document.body)

async function open(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/', locale: 'ko', stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
  return wrapper
}

const line = (w: VueWrapper, tool: string) => w.get(`[data-tool="${tool}"]`)
const state = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-state')).text()
/** The button of a row, by test id: never more than one. */
const button = (w: VueWrapper, tool: string) => line(w, tool).findAll('.tx-act button').map((b) => b.attributes('data-testid'))
const isOff = (w: VueWrapper, tool: string, name: string) => line(w, tool).get(id(name)).attributes('disabled') !== undefined
const toggle = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-toggle')).trigger('click')

// Connection tests belong to the app and outlive the screen.
beforeEach(() => { LOGIN_TOOLS.forEach(forgetTool) })

describe('installing', () => {
  it('shows the stage the install is at, turns the other buttons off, and reads the tools again when it ends', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ git: installed('git'), claude: installedCli('claude') }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('node'), itemWire('codex')])))
    apiFake.on(TOOLS_JOB,
      apiFake.ok(jobWire([itemWire('node', { state: 'running', stage: 'download', received: 22_500_000, total: 50_000_000 }), itemWire('codex')])),
      apiFake.ok(jobWire([itemWire('node', { state: 'running', stage: 'verify', received: 50_000_000, total: 50_000_000 }), itemWire('codex')])))
    const w = await open()
    await toggle(w, 'git')
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => expect([state(w, 'node'), state(w, 'codex')]).toEqual(['대기', '대기']))
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['codex'], reinstall: false }])
    expect(w.find(id('tool-progress')).exists()).toBe(false)
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'node')).toBe('내려받기 45%'))
    expect(line(w, 'node').get(`${id('tool-progress')} i`).attributes('style')).toContain('45%')
    expect(line(w, 'codex').find(id('tool-progress')).exists()).toBe(false)
    expect([button(w, 'node'), button(w, 'codex')]).toEqual([['tool-cancel'], []])
    expect([isOff(w, 'git', 'tool-reinstall'), isOff(w, 'git', 'tool-remove'), isOff(w, 'claude', 'tool-test')]).toEqual([true, true, true])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'node')).toBe('확인'))
    expect(w.find(id('tool-progress')).exists()).toBe(false)

    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('node', { state: 'done', stage: 'done' }), itemWire('codex', { state: 'done', stage: 'done' })], { state: 'done', cancellable: false })))
    serveTools(toolsWire({ git: installed('git'), node: installed('node'), claude: installedCli('claude'), codex: installedCli('codex') }))
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'codex')).toBe('설치됨'))
    expect(isOff(w, 'git', 'tool-reinstall')).toBe(false)
  })

  it.each([
    ['gemini', '연결 테스트'], ['excel', null], ['browser', null],
  ])('installs and deletes %s', async (tool, next) => {
    const clock = fakeClock()
    serveTools(toolsWire())
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire(tool, { state: 'running', stage: 'install' })])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire(tool, { state: 'done', stage: 'done' })], { state: 'done', cancellable: false })))
    const remove = apiFake.on(TOOLS_REMOVE, apiFake.ok({ ok: true }))
    const w = await open()
    await line(w, tool).get(id('tool-install')).trigger('click')
    await waitUntil(() => expect([state(w, tool), button(w, tool), line(w, tool).get(id('tool-version')).text()]).toEqual(['설치', ['tool-cancel'], '']))
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: [tool], reinstall: false }])
    serveTools(toolsWire({ [tool]: tool === 'gemini' ? installedCli(tool) : installed(tool) }))
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, tool)).toBe('설치됨'))
    expect(line(w, tool).findAll('.tx-act button').map((b) => b.text())).toEqual(next ? [next] : [])
    await toggle(w, tool)
    await line(w, tool).get(id('tool-remove')).trigger('click')
    await settle()
    serveTools(toolsWire())
    await page.findAll('.ui-confirm-actions button')[1]!.trigger('click')
    await waitUntil(() => expect(state(w, tool)).toBe('설치 안 됨'))
    expect(remove.requests.map((r) => r.path)).toEqual([`/api/v1/system/tools/${tool}`])
  })

  it('installs LibreOffice as a package of the server, which is not deleted from here', async () => {
    const clock = fakeClock()
    serveTools(toolsWire())
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('libreoffice', { state: 'running', stage: 'install' })])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('libreoffice', { state: 'done', stage: 'done' })], { state: 'done', cancellable: false })))
    const w = await open()
    await line(w, 'libreoffice').get(id('tool-install')).trigger('click')
    await waitUntil(() => expect([state(w, 'libreoffice'), button(w, 'libreoffice')]).toEqual(['설치', ['tool-cancel']]))
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['libreoffice'], reinstall: false }])
    serveTools(toolsWire({ libreoffice: onSystem('soffice', { version: '24.2.7.2' }) }))
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'libreoffice')).toBe('설치됨'))
    await toggle(w, 'libreoffice')
    expect(['tool-version', 'tool-path'].map((name) => line(w, 'libreoffice').get(id(name)).text())).toEqual(['24.2.7.2', '/usr/bin/soffice'])
    expect(line(w, 'libreoffice').findAll('button').map((b) => b.attributes('data-testid'))).toEqual(['tool-toggle'])
  })

  it('follows an install that was already running, and cancels it only while that is possible', async () => {
    const clock = fakeClock()
    const running = (cancellable: boolean) => jobWire([itemWire('claude', { state: 'running', stage: 'install' })], { cancellable })
    serveTools(toolsWire({}, { install: running(false) }))
    apiFake.on(TOOLS_JOB, apiFake.ok(running(true)))
    const cancel = apiFake.on(TOOLS_CANCEL, apiFake.ok(running(false)))
    const w = await open()
    expect(state(w, 'claude')).toBe('설치')
    expect(isOff(w, 'claude', 'tool-cancel')).toBe(true)
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(false))
    await line(w, 'claude').get(id('tool-cancel')).trigger('click')
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(true))
    expect(cancel.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/installs/job-one'])
  })

  it('reinstalls from the opened row and forgets the earlier connection test', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ claude: installedCli('claude') }))
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('claude')])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('claude', { state: 'done', stage: 'done' })], { state: 'done' })))
    const w = await open()
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '연결됨')
    await toggle(w, 'claude')
    await line(w, 'claude').get(id('tool-reinstall')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '대기')
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['claude'], reinstall: true }])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => state(w, 'claude') === '설치됨')
  })

  it('shows a refused install at the tool and picks up the install that is running', async () => {
    fakeClock()
    serveTools(toolsWire(), toolsWire({}, { install: jobWire([itemWire('node', { state: 'running', stage: 'verify' })]) }))
    apiFake.on(TOOLS_INSTALL, httpError(409, { ok: false, error: 'install_busy' }))
    const w = await open()
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => state(w, 'node') === '확인')
    expect(line(w, 'codex').get(id('tool-error')).text()).toBe('다른 설치가 진행 중입니다.')
    expect(isOff(w, 'codex', 'tool-install')).toBe(true)
  })
})

describe('deleting', () => {
  it('asks once, then deletes and reads the tools again', async () => {
    serveTools(toolsWire({ codex: installedCli('codex') }))
    const remove = apiFake.on(TOOLS_REMOVE, apiFake.ok({ ok: true }))
    const w = await open()
    await toggle(w, 'codex')
    await line(w, 'codex').get(id('tool-remove')).trigger('click')
    await settle()
    expect(page.get('.ui-confirm-title').text()).toBe('Codex을(를) 삭제할까요?')
    expect(remove.requests).toHaveLength(0)
    serveTools(toolsWire())
    await page.findAll('.ui-confirm-actions button')[1]!.trigger('click')
    await waitUntil(() => state(w, 'codex') === '설치 안 됨')
    expect(remove.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/codex'])
    expect(line(w, 'codex').find(id('tool-toggle')).exists()).toBe(false)
  })
})
