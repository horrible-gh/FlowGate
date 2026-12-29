import { computed, watchEffect } from 'vue'
import { useRouter } from 'vue-router'
import { useCurrentUser } from '@/core/auth/currentUser'
import { allows, loadSettingsAccess, useAccessLists } from './capabilities'
import { isSettingsRequirementMet, serverReportsCapabilities, type SettingsRequirement } from './access'
import type { SettingsIconName } from './icons'

// (D): the one list every settings menu is drawn from — the hub
// cards, the scope headings of the settings navigation (components/SettingsNav) and the sub-navigations.
// A page is offered only when its route is registered in the app router (its view exists) and the
// server's own capabilities allow it (./access → isSettingsRequirementMet): Users and System follow the
// system-scope actions of /auth/me, Team · Workspace settings · Project follow the capabilities of the
// workspaces and projects the person can see, not just their system-admin role.
// A page whose view is not built yet therefore never shows up as "Coming soon" or a disabled
// entry; it appears by registering its route. An older server that sends no capabilities still gets
// the administrator-only menu it had.
// This only narrows what the GUI offers — the server's own permission checks are unchanged.

export type SettingsScopeKey = 'me' | 'manage' | 'project' | 'system'

export interface SettingsPage {
  key: string
  scope: SettingsScopeKey
  /**
   * What the server must allow for the page to be offered: any ONE of these system actions (`system.user.read`…),
   * or — for the project screens — one of the `project` actions in at least one project the person can see, or —
   * for teams and workspaces — one of the `workspace` actions in at least one workspace. A page without `requires`
   * is open to every signed-in person. The rule itself lives in access.ts (`isSettingsRequirementMet`), shared
   * with the route guard so menu and URL always agree.
   */
  requires?: SettingsRequirement
  /** Route name in the app router; the page is hidden while no route has this name. */
  routeName: string
  /** Path inside the /app router base. */
  path: string
  labelKey: string
  icon: SettingsIconName
  /** Small heading the page is listed under in its scope's sub-navigation (System, mockup ⑩). */
  groupKey?: string
  /** Offered only when the server reports capabilities (the screens that need the new server API). */
  modern?: boolean
}

const SYSTEM_READ: SettingsRequirement = { system: ['system.settings.read'] }
const SYSTEM_MANAGE: SettingsRequirement = { system: ['system.settings.manage'] }

// D §1.2 order. Project's Basic information / Storage path / Git / Members are reached from the project selection, not
// from these menus.
export const SETTINGS_PAGES: readonly SettingsPage[] = [
  { key: 'account', scope: 'me', routeName: 'settings-me-account', path: '/settings/me/account', labelKey: 'gui.settings.me_nav.account', icon: 'user' },
  { key: 'theme', scope: 'me', routeName: 'settings-me-theme', path: '/settings/me/theme', labelKey: 'gui.taskbar.theme', icon: 'gear' },
  { key: 'agents', scope: 'me', routeName: 'settings-me-agents', path: '/settings/me/agents', labelKey: 'gui.agent_screen.title', icon: 'bot' },
  // my defaults of the card run times (GET/PATCH /me/card-run-defaults).
  { key: 'card_run', scope: 'me', routeName: 'settings-me-card-run', path: '/settings/me/card-run', labelKey: 'gui.settings.me_nav.card_run', icon: 'timer' },
  { key: 'security', scope: 'me', routeName: 'settings-me-security', path: '/settings/me/security', labelKey: 'gui.settings.me_nav.security', icon: 'shield' },
  // Manage scope order: users, then teams (people grouped), then workspaces (where teams are added).
  // Users keeps its system action (system.user.read) and is not `modern`: it uses the existing /system/users API, so an
  // older server still offers it to administrators. The old /settings/system/users address redirects here (app router).
  // The former System > All projects entry is gone: its table lives in the project selection screen (views/ProjectSettingsLayout).
  { key: 'users', scope: 'manage', requires: { system: ['system.user.read'] }, routeName: 'settings-manage-users', path: '/settings/manage/users', labelKey: 'gui.settings.users.title', icon: 'user' },
  { key: 'teams', scope: 'manage', modern: true, requires: { system: [], systemAdmin: true, workspace: ['workspace.member.manage'] }, routeName: 'settings-manage-teams', path: '/settings/manage/teams', labelKey: 'gui.settings.manage_nav.teams', icon: 'users' },
  // Management › Workspace (Settings) is a management entry: offered to someone who may manage a workspace, not to
  // every member who may only look at it. The route itself still opens read-only for a
  // member reaching it by URL (access.ts keeps `workspace.view` there).
  { key: 'workspace', scope: 'manage', modern: true, requires: { system: [], workspace: ['workspace.member.manage', 'workspace.admin'] }, routeName: 'settings-workspaces', path: '/settings/workspaces', labelKey: 'gui.settings.manage_nav.workspaces', icon: 'grid' },
  { key: 'project', scope: 'project', requires: { system: ['system.settings.read'], project: ['project.settings.read', 'project.member.read'] }, routeName: 'settings-project', path: '/settings/project', labelKey: 'gui.settings.project_nav.select', icon: 'folder' },
  // System is split by what a setting is about (never by whether it needs a restart):
  // Server (General · Connection · Security keys · Log · Diagnostics · Voice input) and Runtime (AI work · Command execution ·
  // Tool installation · Environment variables · PATH · System agents). The former AI execution / Connection · Log / Server startup settings addresses redirect (app router).
  { key: 'general', scope: 'system', requires: SYSTEM_READ, routeName: 'settings-system-general', path: '/settings/system/general', labelKey: 'gui.settings.system_nav.general', icon: 'gear', groupKey: 'gui.settings.system_groups.server' },
  { key: 'connection', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-connection', path: '/settings/system/connection', labelKey: 'gui.settings.system_nav.connection', icon: 'globe', groupKey: 'gui.settings.system_groups.server' },
  { key: 'keys', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-keys', path: '/settings/system/keys', labelKey: 'gui.settings.system_nav.keys', icon: 'key', groupKey: 'gui.settings.system_groups.server' },
  { key: 'logs', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-logs', path: '/settings/system/logs', labelKey: 'gui.settings.system_nav.logs', icon: 'log', groupKey: 'gui.settings.system_groups.server' },
  { key: 'voice', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-voice', path: '/settings/system/voice', labelKey: 'gui.settings.system_nav.voice', icon: 'mic', groupKey: 'gui.settings.system_groups.server' },
  // the server's operating values, moved here from environment variables.
  { key: 'work', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-work', path: '/settings/system/work', labelKey: 'gui.settings.system_nav.work', icon: 'timer', groupKey: 'gui.settings.system_groups.runtime' },
  { key: 'commands', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-commands', path: '/settings/system/commands', labelKey: 'gui.settings.system_nav.commands', icon: 'terminal', groupKey: 'gui.settings.system_groups.runtime' },
  { key: 'tools', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-tools', path: '/settings/system/tools', labelKey: 'gui.settings.system_nav.tools', icon: 'download', groupKey: 'gui.settings.system_groups.runtime' },
  // Environment variables · PATH. The /env-vars · /system-paths · /commands API answers `is_admin` only, hence systemAdmin
  // (those tabs stay with a system administrator). The AI CLI environment passthrough belongs here, a start-time
  // value that system.settings.manage has always changed, so that action opens the screen too (same rule as access.ts).
  { key: 'env', scope: 'system', requires: { system: ['system.settings.manage'], systemAdmin: true }, routeName: 'settings-system-env', path: '/settings/system/env', labelKey: 'gui.settings.system_nav.env', icon: 'code', groupKey: 'gui.settings.system_groups.runtime' },
  { key: 'agents', scope: 'system', requires: SYSTEM_MANAGE, routeName: 'settings-system-agents', path: '/settings/system/agents', labelKey: 'gui.settings.system_nav.agents', icon: 'bot', groupKey: 'gui.settings.system_groups.runtime' },
]

/** The settings pages the signed-in person may open from a menu right now, in menu order. */
export function useSettingsMenu() {
  const router = useRouter()
  const { user, status } = useCurrentUser()
  const lists = useAccessLists()

  // The workspace and project capabilities are read once, the first time a menu needs them (only
  // when the server reports capabilities at all).
  watchEffect(() => {
    if (status.value === 'ready' && serverReportsCapabilities(user.value) && lists.status.value === 'idle') void loadSettingsAccess()
  })

  return computed<SettingsPage[]>(() => {
    // Until /auth/me has answered nothing that needs a permission is offered (as before: no flash of a menu).
    const ready = status.value === 'ready'
    const person = ready ? user.value : null
    const modern = serverReportsCapabilities(person)
    const snapshot = { status: lists.status.value, workspaces: lists.workspaces.value }
    const pages = SETTINGS_PAGES.filter(
      (page) =>
        router.hasRoute(page.routeName)
        && (!page.modern || modern)
        && (!page.requires || (ready && isSettingsRequirementMet(page.requires))),
    )
    // With one workspace (and no way to create another) the Workspace entry is the "Workspace settings"
    // screen itself, no list in between.
    const single =
      snapshot.status === 'ready' && snapshot.workspaces.length === 1 && !allows(person?.capabilities, 'system.workspace.create')
        ? snapshot.workspaces[0]
        : null
    return pages.map((page) =>
      page.key === 'workspace' && single
        ? { ...page, path: `/settings/workspaces/${encodeURIComponent(single.workspace_id)}`, labelKey: 'gui.settings.manage_nav.workspace_settings' }
        : page,
    )
  })
}
