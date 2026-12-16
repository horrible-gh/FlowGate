import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import ProjectExplorer from '@/features/project/explorer/ProjectExplorer.vue'
import { useProjectStore } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  NODES, TREE_ROUTE, clickRow, expandGroup, labels, mountExplorer, rawNode, row, serveTree, treeBody, treeReads,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const FORCED = { include_terminal: 'false', force: 'true', include_archived: 'false' }

describe('ProjectExplorer — Project > Group > Flow', () => {
  it('shows the project as Project > Group > Flow without documents or v0.1 names', async () => {
    serveTree()
    const w = await mountExplorer()

    // Project root is open by default, Groups closed.
    expect(labels(w, 'project')).toEqual(['Alpha'])
    expect(labels(w, 'group')).toEqual(['UI 개선', 'core', 'Empty group'])
    expect(labels(w, 'flow')).toEqual([])

    await expandGroup(w, 'UI 개선')
    expect(labels(w, 'flow')).toEqual(['Designer v0.2', 'Canvas'])

    const text = w.text()
    expect(text).not.toContain('Explorer spec')
    expect(text).not.toContain('Uncategorized')
    expect(text).not.toMatch(/Module|Document|모듈|문서/)
    expect(row(w, 'Alpha').attributes('aria-level')).toBe('1')
    expect(row(w, 'UI 개선').attributes('aria-level')).toBe('2')
    expect(row(w, 'Canvas').attributes('aria-level')).toBe('3')
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('true')
    expect(row(w, 'core').attributes('aria-expanded')).toBe('false')
  })

  it('follows the current Project of features/project when no projectId is given', async () => {
    serveTree()
    const CurrentProject = defineComponent({
      setup() {
        useProjectStore().setCurrentProject({
          id: 'p', name: 'Alpha', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [],
        })
        return () => h(ProjectExplorer)
      },
    })
    const { wrapper } = await mountApp(CurrentProject)
    await settle(3)
    expect(treeReads()[0].path).toBe('/api/v1/projects/p/groups/tree')
    expect(labels(wrapper, 'project')).toEqual(['Alpha'])
  })

  it('reads the tree through the project store (pruned variant) and reuses its cache', async () => {
    serveTree()
    // The explorer is shown, removed and shown again inside one app, so both instances share one project store.
    const Toggled = defineComponent({
      props: { show: { type: Boolean, default: true } },
      setup: (props) => () => (props.show ? h(ProjectExplorer, { projectId: 'p' }) : null),
    })
    const { wrapper } = await mountApp(Toggled, { props: { show: true } })
    await settle(3)
    expect(treeReads()).toHaveLength(1)
    expect(treeReads()[0].query).toEqual({ include_terminal: 'false', force: 'false', include_archived: 'false' })
    await wrapper.setProps({ show: false })

    // A second instance answers from the store cache — no second request path.
    await wrapper.setProps({ show: true })
    await settle(3)
    expect(treeReads()).toHaveLength(1)
    expect(labels(wrapper, 'group')).toEqual(['UI 개선', 'core', 'Empty group'])
  })

  it('shows empty Group / Flow hints', async () => {
    serveTree()
    const w = await mountExplorer()
    await expandGroup(w, 'Empty group')
    expect(row(w, 'Empty group').find('[data-test="project-explorer-no-flows"]').exists()).toBe(true)
    w.unmount()

    serveTree([NODES[0]])
    const empty = await mountExplorer()
    expect(empty.find('[data-test="project-explorer-no-groups"]').exists()).toBe(true)
  })

  it('shows the no-project state and makes no request without a project', async () => {
    const w = await mountExplorer({ projectId: null })
    // The guide and the [프로젝트 열기] button, still with no request.
    expect(w.find('[data-test="project-explorer-no-project"]').exists()).toBe(true)
    expect(w.get('[data-test="project-explorer-no-project"]').text()).toContain('프로젝트를 여세요')
    expect(w.get('[data-test="project-explorer-open-project"]').text()).toBe('프로젝트 열기')
    expect(w.findAll('[data-explorer-row]')).toHaveLength(0)
    expect(w.find('[data-test="project-explorer-search"]').attributes('disabled')).toBeDefined()
    expect(apiFake.requests).toEqual([])
  })
})

describe('ProjectExplorer — search', () => {
  it('filters Project/Group/Flow names while keeping and revealing ancestors', async () => {
    serveTree()
    const w = await mountExplorer()
    const search = w.find('[data-test="project-explorer-search"]')
    expect(search.attributes('type')).toBe('text') // The right-hand clear button is the only X.
    expect(w.find('[data-test="project-explorer-search-clear"]').exists()).toBe(false)
    await search.setValue('designer')
    expect(w.findAll('[data-test="project-explorer-search-clear"]')).toHaveLength(1)
    await settle()

    expect(labels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2'])
    expect(row(w, 'UI 개선').attributes('aria-expanded')).toBe('true')

    // A Group match keeps that Group (with its Flows) under the Project.
    await w.find('[data-test="project-explorer-search"]').setValue('core')
    await settle()
    expect(labels(w, 'group')).toEqual(['core'])
    await expandGroup(w, 'core')
    expect(labels(w, 'flow')).toEqual(['Engine'])

    // Clearing the query brings back the pre-search expansion (UI improvement was never opened).
    await w.find('[data-test="project-explorer-search-clear"]').trigger('click')
    await settle()
    expect(labels(w, 'group')).toEqual(['UI 개선', 'core', 'Empty group'])
    expect(labels(w, 'flow')).toEqual([])
  })

  it('does not match document titles and shows the no-result state', async () => {
    serveTree()
    const w = await mountExplorer()
    await w.find('[data-test="project-explorer-search"]').setValue('Explorer spec')
    await settle()
    expect(w.find('[data-test="project-explorer-tree"]').exists()).toBe(false)
    expect(w.find('[data-test="project-explorer-no-results"]').exists()).toBe(true)
  })
})

describe('ProjectExplorer — loading and errors', () => {
  it('shows the loading state while the first read is pending', async () => {
    const held = apiFake.hold()
    apiFake.on(TREE_ROUTE, held.reply)
    const w = await mountExplorer()
    expect(w.find('[data-test="project-explorer-loading"]').exists()).toBe(true)
    held.release(apiFake.ok(treeBody(NODES)))
    await settle(3)
    expect(w.find('[data-test="project-explorer-loading"]').exists()).toBe(false)
    expect(labels(w, 'project')).toEqual(['Alpha'])
  })

  it('shows a blocking error on initial failure and recovers on retry', async () => {
    apiFake.on(TREE_ROUTE, serverError())
    const w = await mountExplorer()
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(true)
    expect(w.find('[data-test="project-explorer-tree"]').exists()).toBe(false)

    serveTree()
    await w.find('[data-test="project-explorer-retry"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(false)
    expect(labels(w, 'group')).toEqual(['UI 개선', 'core', 'Empty group'])
    expect(treeReads().at(-1)!.query).toEqual(FORCED)
  })

  it('keeps the rendered tree on refresh failure, shows a notice and retries', async () => {
    serveTree()
    const w = await mountExplorer()
    await expandGroup(w, 'UI 개선')
    await clickRow(w, 'Canvas')

    apiFake.on(TREE_ROUTE, serverError())
    await w.setProps({ refreshToken: 1 })
    await settle(3)
    expect(w.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(true)
    expect(labels(w, 'flow')).toEqual(['Designer v0.2', 'Canvas'])
    expect(row(w, 'Canvas').attributes('aria-selected')).toBe('true')

    serveTree([
      ...NODES,
      rawNode({ id: 'p.ui.0004', parent_id: 'module:p:ui', node_type: 'group', label: 'Inspector' }),
    ])
    await w.find('[data-test="project-explorer-refresh-retry"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(false)
    expect(labels(w, 'flow')).toEqual(['Designer v0.2', 'Canvas', 'Inspector'])
    // The forced refresh bypasses the store cache.
    expect(treeReads().at(-1)!.query).toEqual(FORCED)
  })

  it('the header refresh button forces a fresh read', async () => {
    serveTree()
    const w = await mountExplorer()
    await w.find('[data-test="project-explorer-refresh"]').trigger('click')
    await settle(3)
    expect(treeReads()).toHaveLength(2)
    expect(treeReads()[1].query).toEqual(FORCED)
  })

  it('resets to the new project when the project changes', async () => {
    serveTree()
    const w = await mountExplorer()
    await w.find('[data-test="project-explorer-search"]').setValue('core')
    serveTree([
      rawNode({ id: 'project:q', parent_id: null, node_type: 'project', label: 'Beta' }),
      rawNode({ id: 'module:q:m', parent_id: 'project:q', node_type: 'module', label: 'm' }),
    ])
    await w.setProps({ projectId: 'q' })
    await settle(3)
    expect(labels(w, 'project')).toEqual(['Beta'])
    expect(labels(w, 'group')).toEqual(['m'])
    expect((w.find('[data-test="project-explorer-search"]').element as HTMLInputElement).value).toBe('')
  })
})
