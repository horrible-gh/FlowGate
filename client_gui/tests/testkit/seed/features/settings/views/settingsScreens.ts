// Settings screens fixtures: answers of the workspace, user and security screens, the settings router with its /app base, and the reads every settings frame makes.
import { serveSeededUserRefresh } from '@testkit/seed/shared/permissions/capabilities'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import {
  SettingsHubView, SystemSecurityView, SystemUsersView, WorkspaceDetailView, WorkspaceListView,
} from '@/features/settings'
import type {
  ChangeImpactRow, SecurityResponse, SystemUsersResponse, WorkspaceDetail, WorkspaceListResponse,
} from '@/features/settings/types'
import { apiFake, type RecordedRequest, type ReplyInput } from '@testkit/network/apiFake'
import { STARTUP_VIEW } from '@testkit/seed/features/settings/components/startupFixtures'

let registered = false

function settingsRouter(): Router {
  const stub = { template: '<div />' }
  return createRouter({
    history: createMemoryHistory('/app'),
    routes: [
      { path: '/settings', name: 'settings', component: SettingsHubView },
      { path: '/settings/workspaces', component: WorkspaceListView },
      { path: '/settings/workspaces/:workspaceId', component: WorkspaceDetailView, props: true },
      { path: '/settings/manage/users', name: 'settings-manage-users', component: SystemUsersView },
      { path: '/settings/system/security', component: SystemSecurityView },
      { path: '/:rest(.*)*', component: stub },
    ],
  })
}

/** Mount the view the settings router matches for `url`, in a router whose base is /app. */
export async function mountAt(url: string): Promise<{ wrapper: VueWrapper; router: Router }> {
  if (!registered) {
    registerAppMessages(i18n)
    registered = true
  }
  i18n.global.locale.value = 'ko'
  const pinia = createPinia()
  setActivePinia(pinia)
  const router = settingsRouter()
  await router.push(url)
  await router.isReady()
  const view = router.currentRoute.value.matched[0].components!.default
  const workspaceId = router.currentRoute.value.params.workspaceId as string | undefined
  const host = document.createElement('div')
  document.body.appendChild(host)
  const wrapper = mount(view as never, {
    props: workspaceId ? { workspaceId } : {},
    attachTo: host,
    global: { plugins: [pinia, i18n, router], stubs: { teleport: true } },
  })
  return { wrapper: wrapper as unknown as VueWrapper, router }
}

/** The reads every settings screen makes around itself: the workspaces and projects of the menu, and the start-time view. */
export function serveFrame(workspaces: unknown = { can_create: true, workspaces: [] }) {
  serveSeededUserRefresh()
  return {
    workspaces: apiFake.on('GET /api/v1/workspaces', apiFake.ok(workspaces)),
    projects: apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] })),
    startup: apiFake.on('GET /api/v1/system/startup-settings', apiFake.ok(STARTUP_VIEW)),
  }
}

/**
 * An access change the way the server answers it: the same request is sent as a preview first (`?preview=true`) and
 * then applied with the revision that preview gave (`?revision=7`).
 */
export const changeReply = (result: unknown, impact: ChangeImpactRow[] = []): ReplyInput =>
  (request: RecordedRequest) => (request.query.preview ? apiFake.ok({ revision: 7, impact }) : apiFake.ok({ revision: 8, result }))

export function workspaceList(): WorkspaceListResponse {
  return {
    can_create: true,
    workspaces: [
      {
        workspace_id: 'ws_default', name: 'FlowGate Workspace', status: 'active', is_default: true, member_count: 12,
        project_count: 4, ai_policy_mode: 'allowlist', owner: { user_id: 'u1', username: 'Jung-Min Shin', email: null },
        my_role: 'owner', can_manage: true, can_admin: true,
      },
      {
        workspace_id: 'ws_lab', name: 'Personal Lab', status: 'active', is_default: false, member_count: 1,
        project_count: 0, ai_policy_mode: 'off', owner: { user_id: 'u1', username: 'Jung-Min Shin', email: null },
        my_role: 'owner', can_manage: true, can_admin: true,
      },
      {
        workspace_id: 'ws_arc', name: 'Archive Team', status: 'disabled', is_default: false, member_count: 3,
        project_count: 1, ai_policy_mode: 'off', owner: { user_id: 'u2', username: 'Kim Minseo', email: null },
        my_role: null, can_manage: true, can_admin: true,
      },
    ],
  }
}

export function detail(overrides: Partial<WorkspaceDetail> = {}): WorkspaceDetail {
  return {
    ...workspaceList().workspaces[0],
    members: [
      { user_id: 'u1', username: 'Jung-Min Shin', email: 'admin@flowgate.local', role: 'owner', state: 'active', is_system_admin: true, last_login_at: null, joined_at: null, project_count: 2 },
      { user_id: 'u2', username: 'Kim Minseo', email: 'minseo@flowgate.local', role: 'admin', state: 'active', is_system_admin: false, last_login_at: null, joined_at: null, project_count: 2 },
      { user_id: 'u3', username: 'Park Jiwon', email: 'jiwon@example.com', role: 'member', state: 'invited', is_system_admin: false, last_login_at: null, joined_at: null, project_count: 0 },
    ],
    projects: [
      { project_id: 'flowgate', project_name: 'FlowGate', is_active: true },
      { project_id: 'mirage', project_name: 'MirageGlass', is_active: true },
    ],
    active_project_count: 2,
    access: {
      defaults: { owner: 'admin', admin: 'dev', member: 'none' },
      exceptions: [{ project_id: 'flowgate', user_id: 'u3', access: 'review' }],
    },
    policy: {
      ai_mode: 'allow',
      allowlist: [{ resource_type: 'provider', resource_id: 'aip_a', name: 'OpenAI · GPT', available: true, status: 'approved', source: 'admin' }],
      project_create: 'owner_admin',
    },
    ...overrides,
  } as WorkspaceDetail
}

export function users(): SystemUsersResponse {
  return {
    summary: { total: 3, active: 2, invited: 1, disabled: 0, admins: 1, tfa_missing: 2, tfa_enabled: 1, no_workspace: 1 },
    workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace' }],
    users: [
      { user_id: 'u1', username: 'Jung-Min Shin', email: 'admin@flowgate.local', is_admin: true, state: 'active', tfa_enabled: true, workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace', role: 'owner' }], last_login_at: null, created_at: '2026-03-02T00:00:00+00:00' },
      { user_id: 'u2', username: 'Kim Minseo', email: 'minseo@flowgate.local', is_admin: false, state: 'active', tfa_enabled: false, workspaces: [{ workspace_id: 'ws_default', name: 'FlowGate Workspace', role: 'admin' }], last_login_at: null, created_at: '2026-04-18T00:00:00+00:00' },
      { user_id: 'u3', username: 'Park Jiwon', email: 'jiwon@example.com', is_admin: false, state: 'invited', tfa_enabled: false, workspaces: [], last_login_at: null, created_at: '2026-09-30T00:00:00+00:00' },
    ],
  } as SystemUsersResponse
}

export function security(overrides: Partial<SecurityResponse['policy']> = {}): SecurityResponse {
  return {
    policy: {
      tfa_scope: 'admin', tfa_grace_days: 7, recovery_codes: true, password_min_length: 10,
      lock_attempts: 5, lock_minutes: 15, idle_timeout: '8h', logout_on_tighten: false, ...overrides,
    },
    people: [
      { user_id: 'u1', username: 'Jung-Min Shin', is_admin: true, tfa_enabled: true, state: 'active' },
      { user_id: 'u4', username: 'Choi Yuna', is_admin: true, tfa_enabled: false, state: 'active' },
      { user_id: 'u2', username: 'Kim Minseo', is_admin: false, tfa_enabled: false, state: 'active' },
    ],
  } as SecurityResponse
}
