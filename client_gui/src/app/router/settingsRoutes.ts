import { defineComponent } from 'vue'
import type { RouteRecordRaw } from 'vue-router'
import { SettingsLayout, SETTINGS_UNKNOWN_ROUTE } from '@/features/settings/routing'
import NotFoundView from '../views/NotFoundView.vue'

// The table of the settings screens, used by both routers that open them: the app's (./index.ts) and the one the phone
// keeps inside More > Settings, where the address bar stays at / (app/mobile/panes/more/settings/phoneSettingsRouter.ts).
//
// /app/settings is the settings area: every screen is a lazily loaded
// child of SettingsLayout. `meta.settingsAccess: 'admin'` marks the Project/System screens that only
// a system administrator is shown (the access guard also treats every /settings/project… and
// /settings/system… path that way). My Settings' me/account and me/security are open to every
// signed-in person. System › General (system/general) and System Agent (system/agents) are
// administrator screens, and so is the project area: the
// selection area `project` (ProjectSettingsLayout, which reads the project list once) with its
// read-only sections project/:projectId/{general,paths,git} as children. The retired
// /settings/workspaces[/…] and /settings/system/security, and any other unknown /settings/* path
// (e.g. /settings/project/p1 without a section), are replaced by the overview
// (installSettingsAccessGuard). The settings menus list a screen only once its route below exists.
// /settings/project without a project: ProjectSettingsLayout renders the hint (or, for a system
// administrator, the table of every project), nothing renders here. Manage › Users (manage/users)
// opens with system.user.read, the same action it needed under System before.
//
// who opens a screen is decided by the server's capabilities (features/settings/access):
// Team (manage/teams), Workspace (workspaces, workspaces/:workspaceId — one workspace goes straight to its
// settings) and Project › Members (project/:projectId/members) are new; the Workspace screens are open
// only on a server that reports capabilities (an older one keeps them retired, so they land on the
// overview), and Project / System screens open for whoever the server allows, not only administrators.
//
// Menu move: Users lives at manage/users (same view, same system.user.read requirement). The old
// system/users address redirects there keeping its query and hash (?create=1, #2fa=none), and the old
// system/projects address redirects to the project selection, which now carries the all-projects table
// for people with system.settings.read. The access guard judges the final, redirected address.
const ProjectSelectionBody = defineComponent({ name: 'ProjectSelectionBody', render: () => null })

export const settingsRoute: RouteRecordRaw = {
  path: '/settings',
  component: SettingsLayout,
  meta: { navKey: 'settings' },
  children: [
    { path: '', name: 'settings', component: () => import('@/features/settings/views/SettingsHubView.vue') },
    {
      path: 'me/account',
      name: 'settings-me-account',
      component: () => import('@/features/settings/views/MeAccountSettingsView.vue'),
    },
    {
      path: 'me/theme',
      name: 'settings-me-theme',
      component: () => import('@/features/settings/views/MeThemeSettingsView.vue'),
    },
    {
      path: 'me/agents',
      name: 'settings-me-agents',
      component: () => import('@/features/settings/views/PersonalAgentSettingsView.vue'),
    },
    {
      // My Settings › Card run time (my defaults of the card run times), open to every signed-in person.
      path: 'me/card-run',
      name: 'settings-me-card-run',
      component: () => import('@/features/settings/views/MeCardRunSettingsView.vue'),
    },
    {
      path: 'me/security',
      name: 'settings-me-security',
      component: () => import('@/features/settings/views/MeSecuritySettingsView.vue'),
    },
    {
      path: 'manage/users',
      name: 'settings-manage-users',
      component: () => import('@/features/settings/views/SystemUsersView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'manage/teams',
      name: 'settings-manage-teams',
      component: () => import('@/features/settings/views/TeamsView.vue'),
    },
    {
      path: 'workspaces',
      name: 'settings-workspaces',
      component: () => import('@/features/settings/views/WorkspaceListView.vue'),
    },
    {
      path: 'workspaces/:workspaceId',
      name: 'settings-workspace-detail',
      component: () => import('@/features/settings/views/WorkspaceDetailView.vue'),
      props: true,
    },
    {
      path: 'system/general',
      name: 'settings-system-general',
      component: () => import('@/features/settings/views/SystemGeneralSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/connection',
      name: 'settings-system-connection',
      component: () => import('@/features/settings/views/SystemConnectionSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/keys',
      name: 'settings-system-keys',
      component: () => import('@/features/settings/views/SystemKeysSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/logs',
      name: 'settings-system-logs',
      component: () => import('@/features/settings/views/SystemLogsSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/work',
      name: 'settings-system-work',
      component: () => import('@/features/settings/views/SystemWorkSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/commands',
      name: 'settings-system-commands',
      component: () => import('@/features/settings/views/SystemCommandSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/agents',
      name: 'settings-system-agents',
      component: () => import('@/features/settings/views/SystemAgentSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/env',
      name: 'settings-system-env',
      component: () => import('@/features/settings/views/SystemEnvSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/voice',
      name: 'settings-system-voice',
      component: () => import('@/features/settings/views/SystemVoiceSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    {
      path: 'system/tools',
      name: 'settings-system-tools',
      component: () => import('@/features/settings/views/SystemToolsSettingsView.vue'),
      meta: { settingsAccess: 'admin' },
    },
    // Former addresses: Users moved to Manage and the all-projects table to the project selection.
    // The redirect keeps the query and hash (?create=1, #2fa=none), and the access guard judges the
    // new address.
    // system/projects lands on the project selection, where the all-projects table of a system administrator now is.
    { path: 'system/users', redirect: (to) => ({ path: '/settings/manage/users', query: to.query, hash: to.hash }) },
    { path: 'system/projects', redirect: (to) => ({ path: '/settings/project', query: to.query, hash: to.hash }) },
    // AI execution became AI work (its Self-check lines moved to Command execution); Server startup settings was split up by
    // subject, starting with Connection (port, bind address, server ID). Connection · Log keeps its address as Connection.
    { path: 'system/run', redirect: (to) => ({ path: '/settings/system/work', query: to.query, hash: to.hash }) },
    { path: 'system/startup', redirect: (to) => ({ path: '/settings/system/connection', query: to.query, hash: to.hash }) },
    {
      path: 'project',
      component: () => import('@/features/settings/views/ProjectSettingsLayout.vue'),
      meta: { settingsAccess: 'admin' },
      children: [
        // The layout itself shows the selection hint; this child only names the bare URL.
        { path: '', name: 'settings-project', component: ProjectSelectionBody },
        {
          path: ':projectId/general',
          name: 'settings-project-general',
          component: () => import('@/features/settings/views/ProjectGeneralReadView.vue'),
        },
        {
          path: ':projectId/paths',
          name: 'settings-project-paths',
          component: () => import('@/features/settings/views/ProjectPathsReadView.vue'),
        },
        {
          path: ':projectId/git',
          name: 'settings-project-git',
          component: () => import('@/features/settings/views/ProjectGitReadView.vue'),
        },
        {
          path: ':projectId/members',
          name: 'settings-project-members',
          component: () => import('@/features/settings/views/ProjectMembersView.vue'),
        },
      ],
    },
    // Never rendered: the access guard replaces every path it matches by the overview.
    { path: ':rest(.*)*', name: SETTINGS_UNKNOWN_ROUTE, component: NotFoundView },
  ],
}
