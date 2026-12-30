import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import SystemConnectionSettingsView from '@/features/settings/views/SystemConnectionSettingsView.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > Connection: the help lines. The settings are kept in memory and answered the way the server does.

const SETTINGS = '/api/v1/system/runtime-settings'
const DOWNLOAD = 'GET /api/v1/system/help/download'
const STEPS = '[data-help-step]'

let saved: Record<string, string>
const settingsBody = () => ({
  items: [
    { key: 'agent_api_base', kind: 'origin', value: saved.agent_api_base, default: '', min: null, max: null },
    { key: 'help_location', kind: 'choice', value: saved.help_location, default: 'internal', min: null, max: null },
    { key: 'help_url', kind: 'url', value: saved.help_url, default: '', min: null, max: null },
  ],
})
const saves = () => apiFake.requests.filter((request) => request.method === 'PATCH' && request.path === SETTINGS).map((request) => request.body)

async function open(start: Record<string, string> = {}): Promise<VueWrapper> {
  Object.assign(saved, start)
  const { wrapper } = await mountApp(SystemConnectionSettingsView, {
    route: '/',
    stubs: { SettingsShell: { template: '<div><slot name="nav" /><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-card="help"]').exists())
  await settle()
  return wrapper
}

const line = (w: VueWrapper, key: string) => w.get(`[data-setting="${key}"]`)
const field = (w: VueWrapper, key: string) => line(w, key).get('[data-testid="setting-input"]')
const openButton = (w: VueWrapper) => w.get('[data-testid="help-open"]')

async function type(w: VueWrapper, key: string, value: string): Promise<void> {
  await field(w, key).setValue(value)
  await field(w, key).trigger('blur')
  await settle(3)
}

beforeEach(() => {
  saved = { agent_api_base: '', help_location: 'internal', help_url: '' }
  apiFake.on('* /*', notFound())
  apiFake.on(`GET ${SETTINGS}`, () => apiFake.ok(settingsBody()))
  apiFake.on(`PATCH ${SETTINGS}`, (request) => {
    Object.assign(saved, (request.body as { updates: Record<string, string> }).updates)
    return apiFake.ok(settingsBody())
  })
  apiFake.on('GET /api/v1/system/version', apiFake.ok({ app_version: '0.2.1', build_id: 'abc1234' }))
})

describe('where the help is served', () => {
  it('shows only the place while the help is internal', async () => {
    const w = await open()
    expect((field(w, 'help_location').element as HTMLSelectElement).value).toBe('internal')
    expect(field(w, 'help_location').findAll('option').map((option) => option.text())).toEqual(['내부 (FlowGate)', '외부 주소'])
    expect(w.findAll(STEPS)).toHaveLength(0)
  })

  it('saves the external place at once and then shows the three numbered steps', async () => {
    const w = await open()
    await field(w, 'help_location').setValue('external')
    await waitUntil(() => w.findAll(STEPS).length === 3)
    await settle(3)
    expect(saves()).toEqual([{ updates: { help_location: 'external' } }])
    expect(w.findAll('.conn-step').map((step) => step.text())).toEqual(['1', '2', '3'])
    expect(w.get('[data-testid="help-file-name"]').text()).toBe('flowgate-help-v0.2.1.zip')

    await field(w, 'help_location').setValue('internal')
    await waitUntil(() => w.findAll(STEPS).length === 0)
  })

  it('shows the reason of a refused place and keeps the saved one', async () => {
    apiFake.on(`PATCH ${SETTINGS}`, httpError(422, { detail: { code: 'invalid_setting', key: 'help_location', reason: 'not_choice', params: {} } }))
    const w = await open()
    await field(w, 'help_location').setValue('external')
    await settle(3)
    expect(line(w, 'help_location').get('[data-testid="setting-problem"]').text()).toBe('목록에서 고르세요')
    expect((field(w, 'help_location').element as HTMLSelectElement).value).toBe('internal')
    expect(w.findAll(STEPS)).toHaveLength(0)
  })
})

describe('the help address', () => {
  it('saves an address with a sub path and opens its first page', async () => {
    const opened = windowOpenCapture()
    const w = await open({ help_location: 'external' })
    await type(w, 'help_url', 'https://example.com/docs/help')
    expect(saves()).toEqual([{ updates: { help_url: 'https://example.com/docs/help' } }])
    expect(openButton(w).attributes('disabled')).toBeUndefined()
    await openButton(w).trigger('click')
    expect(opened.calls).toEqual([{ url: 'https://example.com/docs/help/ko/', target: '_blank', features: 'noopener,noreferrer' }])
  })

  it('opens the first page in the language shown at the click', async () => {
    const opened = windowOpenCapture()
    const w = await open({ help_location: 'external', help_url: 'https://example.com/help/' })
    for (const language of ['en', 'ja'] as const) {
      i18n.global.locale.value = language
      await openButton(w).trigger('click')
    }
    expect(opened.calls.map((call) => call.url)).toEqual(['https://example.com/help/en/', 'https://example.com/help/ja/'])
  })

  it.each(['javascript:alert(1)', 'ftp://example.com/help/', 'example.com/help', 'https://'])('does not save %s', async (value) => {
    const w = await open({ help_location: 'external' })
    await type(w, 'help_url', value)
    expect(line(w, 'help_url').get('[data-testid="setting-problem"]').text()).toBe('http, https 주소만 입력할 수 있습니다')
    expect(saves()).toEqual([])
    expect(openButton(w).attributes('disabled')).toBeDefined()
  })

  it('cannot be opened while no address is saved, nor while one is being saved', async () => {
    const w = await open({ help_location: 'external' })
    expect(openButton(w).attributes('disabled')).toBeDefined()
    await type(w, 'help_url', 'https://example.com/help/')
    expect(openButton(w).attributes('disabled')).toBeUndefined()

    const hold = apiFake.hold()
    apiFake.on(`PATCH ${SETTINGS}`, hold.reply)
    await type(w, 'help_url', '')
    expect(openButton(w).attributes('disabled')).toBeDefined()
    saved.help_url = ''
    hold.release(apiFake.ok(settingsBody()))
    await settle(3)
    expect(openButton(w).attributes('disabled')).toBeDefined()
  })

  it('shows the reason of an address the server refuses', async () => {
    apiFake.on(`PATCH ${SETTINGS}`, httpError(422, { detail: { code: 'invalid_setting', key: 'help_url', reason: 'not_http_url', params: {} } }))
    const w = await open({ help_location: 'external' })
    await type(w, 'help_url', 'https://example.com/help/')
    expect(line(w, 'help_url').get('[data-testid="setting-problem"]').text()).toBe('http, https 주소만 입력할 수 있습니다')
    expect(openButton(w).attributes('disabled')).toBeDefined()
  })

  it('leaves the AI address to its own rule, which takes no sub path', async () => {
    const w = await open()
    await type(w, 'agent_api_base', 'https://example.com/help/')
    expect(line(w, 'agent_api_base').get('[data-testid="setting-problem"]').text()).toContain('http(s)://')
    expect(saves()).toEqual([])
  })
})

describe('the help files', () => {
  it('downloads the zip under the name of the running version', async () => {
    apiFake.on(DOWNLOAD, apiFake.ok('zip'))
    const { downloads } = downloadCapture()
    const w = await open({ help_location: 'external' })
    await w.get('[data-testid="help-download"]').trigger('click')
    await waitUntil(() => downloads.length === 1)
    expect(downloads[0]!.filename).toBe('flowgate-help-v0.2.1.zip')
    expect(w.find('[data-testid="help-download-problem"]').exists()).toBe(false)
  })

  it('says why nothing was downloaded', async () => {
    apiFake.on(DOWNLOAD, httpError(404, { detail: { code: 'help_not_built' } }), httpError(500, {}))
    const { downloads } = downloadCapture()
    const w = await open({ help_location: 'external' })
    const press = () => w.get('[data-testid="help-download"]').trigger('click')
    await press()
    await waitUntil(() => w.find('[data-testid="help-download-problem"]').exists())
    expect(w.get('[data-testid="help-download-problem"]').text()).toBe('이 서버에 도움말 파일이 없습니다')
    await waitUntil(() => w.get('[data-testid="help-download"]').attributes('disabled') === undefined)
    await press()
    await waitUntil(() => w.find('[data-testid="help-download-problem"]').exists())
    expect(w.get('[data-testid="help-download-problem"]').text()).toBe('내려받지 못했습니다')
    expect(downloads).toEqual([])
  })

  it.each([
    ['is being made', { code: 'help_building' }, '도움말 파일을 만드는 중입니다. 잠시 뒤 다시 누르세요'],
    ['could not be made', { code: 'help_not_built', reason: 'npm error code ENOTFOUND' }, '이 서버에 도움말 파일이 없습니다: npm error code ENOTFOUND'],
  ])('says on the file line that the help %s', async (_state, detail, text) => {
    // The Blob of the test browser has no text() of its own.
    const body = Object.assign(new Blob(), { text: async () => JSON.stringify({ detail }) })
    apiFake.on(DOWNLOAD, httpError(404, body))
    const w = await open({ help_location: 'external' })
    await w.get('[data-testid="help-download"]').trigger('click')
    await waitUntil(() => w.find('[data-help-step="file"] [data-testid="help-download-problem"]').exists())
    expect(w.get('[data-testid="help-download-problem"]').text()).toBe(text)
  })

  it('copies the nginx example as it is shown', async () => {
    const clipboard = clipboardFake()
    const w = await open({ help_location: 'external' })
    await w.get('[data-testid="help-copy"]').trigger('click')
    await settle(3)
    expect(clipboard.writes).toEqual([w.get('[data-testid="help-nginx"]').element.textContent])
    expect(clipboard.writes[0]).toContain('alias /var/www/flowgate-help/;')
    expect(w.get('[data-testid="help-copy"]').text()).toBe('복사됨')
  })
})
