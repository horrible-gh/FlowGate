import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { loadRouteLocation } from 'vue-router'
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { rawProject } from '@testkit/seed/app/projectEntryReplies'
import { openShellAt, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { SESSION_TREES, activeTabId, seedSession, sessionTab, tabIds } from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// "Open in Designer" of the Project tab, on the real App with the real Designer under the tab.

const OPEN = '[data-testid="project-open-designer"]'
const ALPHA_TAB = sessionTab('p.ui.0001', 'Designer v0.2')
const BETA_TAB = sessionTab('q.m.0001', 'Beta Flow', null, 'q')

/** The project roots of the Explorer with this mark: `aria-current` is the current project, `aria-selected` the selected row. */
const projectRoots = (wrapper: VueWrapper, mark: 'aria-current' | 'aria-selected') =>
  wrapper.findAll(`[data-test="project-explorer-project"][${mark}="true"]`).map((row) => row.attributes('data-row-id'))

beforeEach(() => {
  scrollIntoViewCapture()
  prepareShell({ trees: SESSION_TREES })
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: ['p', 'q'].map(rawProject) }))
  signedIn({ username: 'test' })
})

/** Alpha and Beta open in the Designer with these Flow tabs, Alpha's Flow active; then Beta's "Open in Designer" is pressed. */
async function openBetaInDesigner(tabs: ReturnType<typeof sessionTab>[]) {
  seedSession({
    projects: [{ projectId: 'p', expandedGroupIds: [] }, { projectId: 'q', expandedGroupIds: [] }],
    tabs,
    activeFlowId: ALPHA_TAB.flowId,
  })
  const { wrapper, router } = await openShellAt('/', { designer: true })
  await (await import('@/core/auth/currentUser')).loadCurrentUser()
  for (const path of ['/designer', '/settings/project/q/general']) await loadRouteLocation(router.resolve(path))
  await router.push('/designer')
  await waitForDesignerShell(wrapper)
  await waitUntil(() => { expect(tabIds(wrapper)).toEqual(tabs.map((tab) => tab.flowId)) })
  await settle(6)
  expect(activeTabId(wrapper)).toBe(ALPHA_TAB.flowId)
  expect(projectRoots(wrapper, 'aria-current')).toEqual(['project:p'])

  await router.push('/settings/project/q/general')
  await waitUntil(() => wrapper.find(OPEN).exists())
  await wrapper.get(OPEN).trigger('click')
  await waitUntil(() => router.currentRoute.value.path === '/designer')
  await settle(6)
  return wrapper
}

describe('Open in Designer while a Flow of another project is active', () => {
  it('switches to the project by its open Flow tab and closes no tab', async () => {
    const wrapper = await openBetaInDesigner([ALPHA_TAB, BETA_TAB])
    expect(tabIds(wrapper)).toEqual([ALPHA_TAB.flowId, BETA_TAB.flowId])
    expect(activeTabId(wrapper)).toBe(BETA_TAB.flowId)
    expect(projectRoots(wrapper, 'aria-current')).toEqual(['project:q'])
    expect(projectRoots(wrapper, 'aria-selected')).toEqual(['project:q'])
  })

  it('only selects a project without a Flow tab: the active Flow stays the work target, as on every opening of a project', async () => {
    const wrapper = await openBetaInDesigner([ALPHA_TAB])
    expect(tabIds(wrapper)).toEqual([ALPHA_TAB.flowId])
    expect(activeTabId(wrapper)).toBe(ALPHA_TAB.flowId)
    expect(projectRoots(wrapper, 'aria-current')).toEqual(['project:p'])
    expect(projectRoots(wrapper, 'aria-selected')).toEqual(['project:q'])
  })
})
