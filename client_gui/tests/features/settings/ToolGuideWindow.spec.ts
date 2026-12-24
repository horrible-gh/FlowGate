import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { TOOLS_READ, guided, installed, onSystem, serveTools, toolsWire } from '@testkit/seed/features/settings/views/toolsReplies'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The guide window of the tool installation screen: what it says for every reason, checking again, the ways to close it,
// and where it opens.

const id = (name: string) => `[data-testid="${name}"]`
const page = new DOMWrapper(document.body)

const GIT = guided('needs_admin', { command: 'sudo apk add git' })
const OFFICE = guided('needs_admin', { command: 'sudo apk add libreoffice' })
const NODE_PAGE = 'https://nodejs.org/en/download'

async function openScreen(locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/', locale, stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
  return wrapper
}

const line = (w: VueWrapper, tool: string) => w.get(`[data-tool="${tool}"]`)
const state = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-state')).text()
const guideButton = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-guide'))
const shown = () => page.findAll('[data-guide]').map((el) => el.attributes('data-guide'))
const content = () => page.get('[data-guide]')
const panel = () => content().element.closest('.ui-modeless-panel') as HTMLElement
const controls = () => content().findAll('button, a').map((el) => el.text())
const recheck = () => content().get(id('guide-recheck'))

async function showGuide(w: VueWrapper, tool: string) {
  await guideButton(w, tool).trigger('click')
  await settle(2)
}

let observers: ResizeObserverFake

beforeEach(() => {
  observers = resizeObserverFake()
  viewportSize(1440, 900)
})

describe('what the window says', () => {
  const ADMIN = '관리자 권한이 필요합니다. 서버에서 실행하세요.'
  const HAND = '이 서버에는 자동으로 설치할 수 없습니다. 직접 설치한 뒤 다시 확인하세요.'

  it.each([
    ['git', 'needs_admin', { command: 'sudo apk add git' }, 'Git 설치 안내', ADMIN, ['복사', '다시 확인']],
    ['node', 'by_hand', { command: 'sudo apk add nodejs npm' }, 'Node.js 설치 안내', HAND, ['복사', '다시 확인']],
    ['node', 'by_hand', { url: NODE_PAGE }, 'Node.js 설치 안내', HAND, ['Node.js 내려받기', '다시 확인']],
    ['gemini', 'unsupported', {}, 'Gemini 설치 안내', 'Alpine Linux에서는 쓸 수 없습니다. Claude나 Codex를 쓰세요.', []],
    ['browser', 'unsupported', {}, '브라우저 설치 안내', 'Alpine Linux에서는 쓸 수 없습니다. Debian이나 Ubuntu 서버가 필요합니다.', []],
    ['excel', 'unsupported', { server: 'Windows ARM64' }, '엑셀 설치 안내', 'Windows ARM64에서는 쓸 수 없습니다.', []],
  ])('for %s with %s and %o', async (tool, reason, guide, title, text, buttons) => {
    serveTools(toolsWire({ [tool]: guided(reason, guide) }))
    await showGuide(await openScreen(), tool)
    expect(panel().querySelector('.ui-modeless-title')?.textContent?.trim()).toBe(title)
    expect(content().get(id('guide-text')).text()).toBe(text)
    const command = 'command' in guide ? guide.command : null
    expect(content().find(id('guide-command')).exists() ? content().get(id('guide-command')).text() : null).toBe(command)
    expect(controls()).toEqual(buttons)
  })

  it('copies the command, and opens the download page in a new tab', async () => {
    const clipboard = clipboardFake()
    serveTools(toolsWire({ git: GIT, node: guided('by_hand', { url: NODE_PAGE }) }))
    const w = await openScreen()
    await showGuide(w, 'git')
    await content().get('.tg-do button').trigger('click')
    await waitUntil(() => expect(clipboard.writes).toEqual(['sudo apk add git']))
    await showGuide(w, 'node')
    const link = content().get(id('guide-download'))
    expect(['href', 'target', 'rel'].map((name) => link.attributes(name))).toEqual([NODE_PAGE, '_blank', 'noopener noreferrer'])
  })

  it.each([
    ['en', 'Guide', 'Browser installation guide', 'Not available on Alpine Linux. A Debian or Ubuntu server is required.'],
    ['ja', '案内', 'ブラウザー のインストール案内', 'Alpine Linux では使用できません。Debian または Ubuntu のサーバーが必要です。'],
  ] as const)('in %s', async (locale, label, title, text) => {
    serveTools(toolsWire({ browser: guided('unsupported') }))
    const w = await openScreen(locale)
    expect(guideButton(w, 'browser').text()).toBe(label)
    await showGuide(w, 'browser')
    expect(panel().querySelector('.ui-modeless-title')?.textContent?.trim()).toBe(title)
    expect(content().text()).toBe(text)
  })
})

describe('checking again', () => {
  it('stays open while the tool is still missing, and closes once it is there', async () => {
    const hold = apiFake.hold()
    const tools = apiFake.on(TOOLS_READ, apiFake.ok(toolsWire({ git: GIT })), hold.reply, apiFake.ok(toolsWire({ git: onSystem('git') })))
    const w = await openScreen()
    await showGuide(w, 'git')
    ;(recheck().element as HTMLElement).focus()
    await recheck().trigger('click')
    expect(recheck().attributes('disabled')).toBeDefined()
    expect(document.activeElement).toBe(panel())
    hold.release(apiFake.ok(toolsWire({ git: GIT })))
    await waitUntil(() => expect(recheck().attributes('disabled')).toBeUndefined())
    expect([shown(), state(w, 'git')]).toEqual([['git'], '설치 안 됨'])
    expect(document.activeElement).toBe(recheck().element)
    await recheck().trigger('click')
    await waitUntil(() => expect(shown()).toEqual([]))
    expect(state(w, 'git')).toBe('설치됨')
    expect(tools.requests.map((r) => r.query)).toEqual([{}, { recheck: 'true' }, { recheck: 'true' }])
  })

  it('needs no new download for a browser whose system libraries are there now', async () => {
    const missing = guided('needs_admin', { command: 'sudo env install-deps' }, { state: 'failed', error: 'system_packages_required' })
    serveTools(toolsWire({ browser: missing }), toolsWire({ browser: installed('browser') }))
    const w = await openScreen()
    expect([state(w, 'browser'), line(w, 'browser').get(id('tool-error')).text()]).toEqual(['설치 실패', '시스템 라이브러리가 필요합니다.'])
    await showGuide(w, 'browser')
    await recheck().trigger('click')
    await waitUntil(() => expect(state(w, 'browser')).toBe('설치됨'))
    expect([shown(), line(w, 'browser').find(id('tool-error')).exists()]).toEqual([[], false])
  })
})

describe('opening and closing', () => {
  it('shows one guide at a time, and closes with the same button, the close button and Esc', async () => {
    serveTools(toolsWire({ git: GIT, libreoffice: OFFICE }))
    const w = await openScreen()
    expect(shown()).toEqual([])
    await showGuide(w, 'git')
    expect([shown(), guideButton(w, 'git').attributes('aria-expanded')]).toEqual([['git'], 'true'])
    await showGuide(w, 'libreoffice')
    expect([shown(), guideButton(w, 'git').attributes('aria-expanded')]).toEqual([['libreoffice'], 'false'])
    await showGuide(w, 'libreoffice')
    expect(shown()).toEqual([])
    await showGuide(w, 'git')
    await new DOMWrapper(panel()).get('[data-modeless-action="close"]').trigger('click')
    expect(shown()).toEqual([])
    await showGuide(w, 'git')
    await new DOMWrapper(document.activeElement!).trigger('keydown', { key: 'Escape' })
    await settle(2)
    expect(shown()).toEqual([])
    expect(document.activeElement).toBe(guideButton(w, 'git').element)
  })

  it('closes when the screen is left', async () => {
    serveTools(toolsWire({ git: GIT }))
    const w = await openScreen()
    await showGuide(w, 'git')
    w.unmount()
    expect(shown()).toEqual([])
  })
})

describe('where it opens', () => {
  it('right under the row at its right edge, as high as its content', async () => {
    serveTools(toolsWire({ git: GIT }))
    const w = await openScreen()
    elementSize(line(w, 'git').element, { left: 300, top: 200, width: 800, height: 58 })
    await showGuide(w, 'git')
    elementSize(panel(), { height: 300 })
    elementSize(content().element.parentElement!, { height: 260 })
    elementSize(content().element, { width: 340, height: 130 })
    observers.resize(content().element, { width: 340, height: 130 })
    await settle(2)
    expect((['left', 'top', 'width', 'height'] as const).map((side) => panel().style[side])).toEqual(['728px', '268px', '372px', '170px'])
  })

  it('fills a 390 px screen', async () => {
    viewportSize(390, 844)
    serveTools(toolsWire({ git: GIT }))
    await showGuide(await openScreen(), 'git')
    expect(panel().classList.contains('is-fullscreen')).toBe(true)
  })
})
