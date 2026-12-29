import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'
import { signIn } from '@testkit/seed/features/settings/settingsReplies'
import { resetProjectState, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// The storage root and the git config of a project, shown as the server answered them: null is Not set, the
// secret only as registered or not, and each field kept apart (the override shadowed by the environment, etc.).

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }

async function open(url: string): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  await router.replace(url)
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return w
}

const waitFor = (w: VueWrapper, selector: string) => waitUntil(() => w.find(selector).exists())
const text = (w: VueWrapper, testid: string) => w.get(`[data-testid="${testid}"]`).text().replace(/\s+/g, ' ').trim()

/** The one input of the Git section, with the default chosen. */
const COMMIT_MODE = 'commit-message-mode'

/** A section panel offers no change control but `inputs`: only Reload / Retry, and the button of the Git settings window. */
const READ_BUTTONS = /-(refresh|retry)$|^git-settings-open$/
function expectReadOnly(w: VueWrapper, panel: string, inputs: string[] = []) {
  const el = w.get(`[data-panel="${panel}"]`)
  expect(el.findAll('input, select, textarea, form').map((e) => e.attributes('data-testid'))).toEqual(inputs)
  for (const b of el.findAll('button')) expect(b.attributes('data-testid')).toMatch(READ_BUTTONS)
}

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-projects-root-git')
  serveSeededUserRefresh()
  resetProjectState()
  serveProjects()
  setCurrentUserWithCaps(ADMIN)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('project storage root and git config values', () => {
  it('p1 paths: the project override shadowed by FLOWGATE_STORAGE_DIR, each field kept apart', async () => {
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(text(w, 'root-configured')).toBe('/srv/flowgate-system')
    expect(text(w, 'root-override')).toBe('/data/p1-override')
    expect(text(w, 'root-effective')).toBe('/env/flowgate')
    expect(text(w, 'root-source')).toBe('환경 변수')
    expect(text(w, 'root-env')).toBe('예 — FLOWGATE_STORAGE_DIR 적용')
    expect(text(w, 'root-override-shadowed')).toContain('FLOWGATE_STORAGE_DIR이 우선')
    expectReadOnly(w, 'project-paths')
  })

  it('p2 paths: null configured and override are Not configured, the default root is the effective one', async () => {
    const w = await open('/settings/project/p2/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(text(w, 'root-configured')).toBe('미설정')
    expect(text(w, 'root-override')).toBe('미설정')
    expect(text(w, 'root-effective')).toBe('/opt/flowgate/storage')
    expect(text(w, 'root-source')).toBe('기본값')
    expect(text(w, 'root-env')).toBe('아니요')
    expect(w.find('[data-testid="root-override-shadowed"]').exists()).toBe(false)
  })

  it('p3 paths: the system setting is the source', async () => {
    const w = await open('/settings/project/p3/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(text(w, 'root-override')).toBe('미설정')
    expect(text(w, 'root-source')).toBe('시스템 설정')
  })

  it('p3 git (configured, no secret or author, disabled)', async () => {
    const w = await open('/settings/project/p3/git')
    await waitFor(w, '[data-testid="git-repo-url"]')
    expect(text(w, 'git-enabled')).toBe('사용 안 함')
    expect(text(w, 'git-finalize-action')).toBe('대기 (wait)')
    expect(text(w, 'git-author-name')).toBe('미설정 (FlowGate 기본값)')
    expect(text(w, 'git-author-email')).toBe('미설정 (FlowGate 기본값)')
    expect(text(w, 'git-secret')).toBe('등록 안 됨')
  })

  it('p2 git (configured=false, config=null): Not configured, not an error', async () => {
    const w = await open('/settings/project/p2/git')
    await waitFor(w, '[data-testid="git-unconfigured"]')
    expect(text(w, 'git-unconfigured')).toContain('Git이 설정되지 않았습니다')
    expect(w.find('[data-testid="git-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="git-repo-url"]').exists()).toBe(false)
    await waitFor(w, `[data-testid="${COMMIT_MODE}"]`)
    expectReadOnly(w, 'project-git', [COMMIT_MODE])
  })

  it.each([['p1', 'git-repo-url'], ['p2', 'git-unconfigured']])('%s git opens the connection window with Git settings', async (project, ready) => {
    const w = await open(`/settings/project/${project}/git`)
    await waitFor(w, `[data-testid="${ready}"]`)
    expect(w.find('[data-test="git-connect-window"]').exists()).toBe(false)
    expect(text(w, 'git-settings-open')).toBe('Git 설정')
    await w.get('[data-testid="git-settings-open"]').trigger('click')
    await waitFor(w, '[data-test="git-connect-window"]')
  })

  it.each([
    ['/settings/project/p1/general', '[data-panel="project-general"]', []],
    ['/settings/project/p1/paths', '[data-testid="root-effective"]', []],
    ['/settings/project/p1/git', '[data-testid="git-repo-url"]', [COMMIT_MODE]],
  ])('%s offers only read buttons and Git settings, and besides the picker only the commit message choice of Git', async (url, ready, inputs) => {
    const w = await open(url)
    await waitFor(w, ready)
    for (const input of inputs) await waitFor(w, `[data-testid="${input}"]`)
    const body = w.get('.settings-shell-view') // the picker sits in the navigation
    for (const b of body.findAll('button')) expect(b.attributes('data-testid')).toMatch(READ_BUTTONS)
    expect(body.findAll('input, select, textarea').map((e) => e.attributes('data-testid'))).toEqual(['project-select', 'project-include-inactive', ...inputs])
    expect(body.findAll('form')).toHaveLength(0)
  })
})
