import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import {
  bootMainAt,
  ENTRY_PROJECT,
  ENTRY_ROLES,
  entryUsername,
  permissionReads,
  readsOf,
  serveDesignerProjectEntry,
} from '@testkit/seed/app/designerEntryReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// Pre-transform the lazily loaded screens before the timed app entries.
beforeAll(async () => {
  await Promise.all([import('@/features/designer'), import('@/features/settings/views/SettingsHubView.vue'), import('@/app/App.vue'), import('@/app/router/index')])
}, 30_000)
beforeEach(() => { scrollIntoViewCapture() })

const $ = (selector: string) => document.querySelector(selector)

describe('/app/designer with a project of the workspace opened', () => {
  it.each(ENTRY_ROLES)('draws the Designer with the project and reads permissions only once or twice in ten seconds as %s', async (role) => {
    const clock = fakeClock()
    // The project event stream connects and never opens, as when the server holds it silent.
    eventSourceFake()
    serveDesignerProjectEntry(role)

    await bootMainAt('/designer')
    const { default: router } = await import('@/app/router/index')
    const { useProjectStore } = await import('@/features/project')
    const { useCurrentUser } = await import('@/core/auth/currentUser')
    const { modelessStyle } = await import('@/core/overlay/modelessRegistry')

    await waitUntil(() => $('[data-test="designer-shell"]') !== null)

    // Taskbar [Open project] lists the projects of the person in the project window.
    await waitUntil(() => $('[data-test="taskbar-pin"][data-pin="project"]') !== null)
    ;($('[data-test="taskbar-pin"][data-pin="project"]') as HTMLButtonElement).click()
    await waitUntil(() => $(`[data-project-id="${ENTRY_PROJECT}"] button.project-row-open`) !== null)
    // [New project] is drawn once the workspace answer is in; only the system administrator can use it.
    await waitUntil(() => $('[data-test="project-new"]') !== null)
    const newProjectEnabled = !($('[data-test="project-new"]') as HTMLButtonElement).disabled

    // The row's [Open] opens the project in the Designer.
    ;($(`[data-project-id="${ENTRY_PROJECT}"] button.project-row-open`) as HTMLButtonElement).click()
    const store = useProjectStore()
    await waitUntil(() => store.currentProjectId === ENTRY_PROJECT)
    const opened = apiFake.requests.length

    await clock.advance(5_000)
    const middle = apiFake.requests.length
    await clock.advance(5_000)
    const inWindow = permissionReads(opened)
    const lastHalf = permissionReads(middle)
    const total = permissionReads()
    const bellReads = readsOf('/api/v1/notifications', opened)

    // The screen after ten seconds in the project, read before the settings overview replaces it.
    const inProject = {
      route: router.currentRoute.value.name,
      path: window.location.pathname,
      shell: $('.gui-app-shell [data-test="designer-shell"]') !== null,
      taskbar: $('[data-test="designer-taskbar"]') !== null,
      taskbarStyle: modelessStyle.value,
      project: store.currentProjectId,
      permissionNoteLines: document.querySelectorAll('[data-test="permission-note-line"]').length,
      headerUser: $('[data-test="designer-header-user"]')?.textContent?.trim() ?? '',
    }

    // The settings overview, where the system administrator's menu lives: the System card and its pages.
    await router.push('/settings')
    await waitUntil(() => $('.settings-hub [data-scope-card]') !== null)
    // A card whose answer is still out (the workspace and project lists of the settings) is not drawn yet.
    await waitUntil(() => $('.settings-hub [data-scope-card="project"]') !== null)
    await clock.advance(300)
    await settle()
    const cards = [...document.querySelectorAll('.settings-hub [data-scope-card]')].map((card) => card.getAttribute('data-scope-card'))
    const systemTags = [...document.querySelectorAll('.settings-hub [data-scope-card="system"] .tag')].map((tag) => tag.textContent?.trim() ?? '')

    // The Designer with the project, for every role.
    expect(inProject.route).toBe('designer')
    expect(inProject.path).toBe('/app/designer')
    expect(inProject.shell).toBe(true)
    expect(inProject.taskbar).toBe(true)
    expect(inProject.taskbarStyle).toBe('modern')
    expect(inProject.project).toBe(ENTRY_PROJECT)
    expect(useCurrentUser().user.value?.username).toBe(entryUsername(role))
    expect(inProject.headerUser).toContain(entryUsername(role))
    expect(newProjectEnabled).toBe(role === 'system_admin')
    // Opening a project without a Flow must not show work-action refusals, whatever the role.
    expect(inProject.permissionNoteLines).toBe(0)
    // The System card with its registered pages is the system administrator's; nobody else gets it.
    expect(router.currentRoute.value.name).toBe('settings')
    if (role === 'system_admin') {
      expect(cards).toContain('system')
      expect(cards).toContain('manage')
      expect(systemTags).toEqual(['General', 'Access', 'Security keys', 'Logs · diagnostics', 'Voice input', 'Tool installation', 'AI work', 'Command runs', 'Environment variables · PATH', 'System agents'])
    } else {
      expect(cards).not.toContain('system')
    }
    expect(cards).toContain('me')
    expect(cards).toContain('project')

    // After opening the project, the permission round (which carries /auth/me and the workspaces) is read once or twice, its
    // single routes not at all, and ui-settings not again (it is read once on entry). The bell keeps its five-second read, but that is a background read and starts no permission round, so the
    // last five seconds carry none of them: nothing comes back on its own while the project stays open.
    expect(bellReads).toBeGreaterThanOrEqual(2)
    expect(inWindow.uiSettings).toBe(0)
    expect(total.uiSettings).toBe(1)
    expect(inWindow.rounds).toBeGreaterThanOrEqual(1)
    expect(inWindow.rounds).toBeLessThanOrEqual(2)
    expect(inWindow.me).toBe(0)
    expect(inWindow.workspaces).toBe(0)
    expect(lastHalf).toEqual({ rounds: 0, me: 0, uiSettings: 0, workspaces: 0 })
  })
})
