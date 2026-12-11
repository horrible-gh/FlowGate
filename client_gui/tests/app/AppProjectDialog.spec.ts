import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { groupTreeReads, serveProjectEntry } from '@testkit/seed/app/projectEntryReplies'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The dialog content is teleported to the body, so it is reached through the document with a bubbling native event.
function clickOn(selector: string): void {
  const element = document.querySelector(selector)
  if (!element) throw new Error(`clickOn: no element for ${selector}`)
  element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

const projectRows = () => document.querySelectorAll('.project-row')

/** Click an entry point of the shell and wait until the dialog lists the projects. */
async function openDialogFrom(wrapper: VueWrapper, selector: string): Promise<void> {
  await wrapper.get(selector).trigger('click')
  await waitUntil(() => projectRows().length > 0)
}

const noProjectGuide = (wrapper: VueWrapper) => wrapper.find('[data-test="project-explorer-no-project"]')

beforeEach(() => {
  scrollIntoViewCapture()

  startShellSession()
  serveProjectEntry()
})

describe('the entry points that open the single Project Dialog', () => {
  it('opens the Dialog from the Sidebar without a route change and keeps the create entry hidden for a non-admin', async () => {
    const { wrapper, router } = await openShellAt('/')

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(window.location.pathname).toBe('/app/')
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
    expect(projectRows()).toHaveLength(2)
    // The create entry waits for the workspace answer, which the shell has asked for by now.
    expect(apiFake.sequence()).toContain('GET /api/v1/workspaces')
    expect(document.querySelector('.pd-intro button')).toBeNull()
    // The Dashboard underneath is untouched: the app never navigated away from it.
    expect(wrapper.find('.dash').exists()).toBe(true)
  })

  it('opens the same Dialog without a route change when the Dashboard Project card is clicked', async () => {
    const { wrapper, router } = await openShellAt('/')

    await openDialogFrom(wrapper, '[data-card-key="projects"]')

    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(window.location.pathname).toBe('/app/')
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
    expect(projectRows()).toHaveLength(2)
  })

  it('leaves the real /projects address to the browser and opens no Dialog on a modified click of the Sidebar entry', async () => {
    const { wrapper, router } = await openShellAt('/')

    const link = wrapper.get('[data-nav-key="projects"]')
    expect(link.attributes('href')).toBe('/app/projects')
    await link.trigger('click', { ctrlKey: true })
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
  })

  it('keeps one Dialog instance whichever entry point opened it', async () => {
    const { wrapper } = await openShellAt('/')

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(1)

    // Closing it and opening it again from the other entry point drives the same overlay.
    clickOn('.pd-head .ui-icon-btn')
    await settle()
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()

    await openDialogFrom(wrapper, '[data-card-key="projects"]')
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(1)
  })

  it('returns to the same screen underneath when the Dialog is closed', async () => {
    const { wrapper, router } = await openShellAt('/git')

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()

    clickOn('.pd-head .ui-icon-btn')
    await settle()

    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(router.currentRoute.value.fullPath).toBe('/git')
    expect(wrapper.get('.gui-coming-soon h1').text()).toBe('Git')
    expect(wrapper.get('[data-nav-key="git"]').classes()).toContain('active')
  })

  it('mounts and opens without error when the stored project id is invalid and the active list is empty', async () => {
    localStorage.setItem('fg_current_project_id', 'does-not-exist')
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
    const { wrapper } = await openShellAt('/')

    await expect(wrapper.get('[data-nav-key="projects"]').trigger('click')).resolves.toBeUndefined()
    await waitUntil(() => document.querySelector('.ui-empty-state-title') !== null)

    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
    expect(document.querySelector('.ui-empty-state-title')?.textContent).toBe('프로젝트가 없습니다.')
  })
})

describe('opening a project from the Dialog', () => {
  it.each([
    ['Sidebar', '[data-nav-key="projects"]'],
    ['Dashboard card', '[data-card-key="projects"]'],
  ])('moves to the Designer with that project selected when a row is opened from the %s', async (_entry, selector) => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await openDialogFrom(wrapper, selector)
    clickOn('[data-project-id="beta"] .project-row-open')
    await waitUntil(() => router.currentRoute.value.name === 'designer')
    await waitUntil(() => wrapper.find('[data-test="project-explorer-tree"] [data-explorer-row]').exists())
    await settle()

    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(router.currentRoute.value.fullPath).toBe('/designer')
    expect(localStorage.getItem('fg_current_branch')).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBe('beta')
    expect(groupTreeReads().map((request) => request.path)).toContain('/api/v1/projects/beta/groups/tree')

    const projectRow = wrapper.get('[data-test="project-explorer-tree"] [data-explorer-row]')
    expect(projectRow.attributes('aria-selected')).toBe('true')
    // The selection is shown, but only an open Flow is the work target.
    expect(wrapper.get('[data-test="designer-left-dock"]').attributes('data-unselected')).toBe('true')
  })

  it('shows no current mark and no default selection when the Dialog is opened again after a project was opened', async () => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    clickOn('[data-project-id="beta"] .project-row-open')
    await waitUntil(() => router.currentRoute.value.name === 'designer')
    await settle()

    await router.push('/')
    await settle()
    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    await settle()

    expect(projectRows()).toHaveLength(2)
    expect(document.querySelector('.project-list [aria-current]')).toBeNull()
    expect(document.querySelector('.project-list')?.textContent).not.toContain('현재')
    expect(document.querySelector('.project-row.is-selected')).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBe('beta')
  })

  it('shows no project in the Designer entered from the Sidebar without opening one, even when an id is stored', async () => {
    localStorage.setItem('fg_current_project_id', 'beta')
    const { wrapper } = await openShellAt('/', { designer: true })

    await wrapper.get('[data-nav-key="designer"]').trigger('click')
    await waitForDesignerShell(wrapper)
    await waitUntil(() => noProjectGuide(wrapper).exists())
    await settle(2)

    expect(wrapper.find('[data-test="project-explorer-tree"]').exists()).toBe(false)
    // The left panel shows the guide with its open-project button instead of a tree.
    expect(noProjectGuide(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-test="project-explorer-open-project"]').exists()).toBe(true)
    expect(wrapper.find('[data-explorer-row][aria-selected="true"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-left-dock"]').attributes('data-unselected')).toBe('true')
    expect(groupTreeReads()).toEqual([])
    // The stored key is left alone; it just does not drive the Designer.
    expect(localStorage.getItem('fg_current_project_id')).toBe('beta')
  })

  it('picks no project when the Dialog is opened and closed without opening one, so the Designer still shows none', async () => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    expect(projectRows()).toHaveLength(2)
    // A row click is only the candidate of the Dialog itself.
    clickOn('[data-project-id="alpha"] .project-row-main')
    await settle()
    clickOn('.pd-head .ui-icon-btn')
    await settle()
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBeNull()

    await wrapper.get('[data-nav-key="designer"]').trigger('click')
    await waitUntil(() => router.currentRoute.value.name === 'designer')
    await waitForDesignerShell(wrapper)
    await waitUntil(() => noProjectGuide(wrapper).exists())
    await settle(2)

    expect(router.currentRoute.value.name).toBe('designer')
    expect(wrapper.find('[data-test="project-explorer-tree"]').exists()).toBe(false)
    expect(noProjectGuide(wrapper).exists()).toBe(true)
    expect(wrapper.get('[data-test="designer-left-dock"]').attributes('data-unselected')).toBe('true')
    expect(groupTreeReads()).toEqual([])
  })

  it('shows the opened project unselected when the Designer is entered later from the Sidebar', async () => {
    const { wrapper, router } = await openShellAt('/', { designer: true })

    await openDialogFrom(wrapper, '[data-nav-key="projects"]')
    clickOn('[data-project-id="beta"] .project-row-open')
    await waitUntil(() => router.currentRoute.value.name === 'designer')
    await settle(2)
    expect(router.currentRoute.value.name).toBe('designer')

    await router.push('/')
    await settle()
    await wrapper.get('[data-nav-key="designer"]').trigger('click')
    await waitUntil(() => router.currentRoute.value.name === 'designer')
    await waitForDesignerShell(wrapper)
    await waitUntil(() => wrapper.find('[data-test="project-explorer-tree"] [data-explorer-row]').exists())
    await settle()

    const projectRow = wrapper.get('[data-test="project-explorer-tree"] [data-explorer-row]')
    expect(projectRow.attributes('aria-selected')).toBe('false')
    expect(wrapper.get('[data-test="designer-left-dock"]').attributes('data-unselected')).toBe('true')
  })
})
