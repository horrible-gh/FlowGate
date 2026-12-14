import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { notifyGetRetry } from '@shared/requestRecovery'
import { apiFake } from '@testkit/network/apiFake'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import {
  FLOW_A, FLOW_B, PID, TREE, expand, holdTree, mountExplorer, mountExplorerOfCurrentProject, requestsTo, row, rowPaths, serveExplorer,
  type ExplorerServer,
} from '@testkit/seed/features/files/explorerServer'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

let server: ExplorerServer
beforeEach(() => {
  server = serveExplorer()
})

describe('Designer File Explorer — tree, scope and interaction', () => {
  it('shows the active Flow tree, folders first, and expands/collapses by click and keys', async () => {
    const w = await mountExplorer()
    // No scope line above the tree; the root row keeps only the project icon and name, without the gray branch / commit text.
    expect(w.find('[data-test="dfx-scope"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-root"]').attributes('aria-label')).toBe(i18n.global.t('gui.designer.file_explorer.root_label'))
    expect(w.get('[data-test="dfx-root-name"]').text()).toBe(PID)
    expect(w.find('[data-test="dfx-root-branch"]').exists()).toBe(false)
    expect(w.find('[data-test="dfx-root-commit"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-root"]').attributes('title')).toBeUndefined()
    expect(w.text()).not.toContain('c0ffee')
    expect(w.text()).not.toContain('로그인 오류 수정')
    expect(w.text()).not.toContain('flow-0001')
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    expect(w.get('[role="tree"]').exists()).toBe(true)

    await expand(w, 'src')
    expect(rowPaths(w)).toEqual(['docs', 'src', 'src/app.ts', 'src/new.ts', 'src/util.ts', 'README.md'])
    expect(row(w, 'src').attributes('aria-expanded')).toBe('true')
    expect(row(w, 'src/app.ts').attributes('aria-level')).toBe('2')

    await row(w, 'src').trigger('keydown', { key: 'ArrowLeft' })
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    await row(w, 'docs').trigger('keydown', { key: 'ArrowRight' })
    expect(rowPaths(w)).toContain('docs/guide.md')
  })

  it('forwards select / open / context intents with project, group, commit and canMutate', async () => {
    const w = await mountExplorer()
    await row(w, 'README.md').trigger('click')
    const select = w.emitted('select')![0][0] as Record<string, any>
    expect(select).toMatchObject({ projectId: PID, groupId: FLOW_A.groupId, commit: 'c0ffee', canMutate: true })
    expect(select.node.path).toBe('README.md')
    expect(row(w, 'README.md').attributes('aria-selected')).toBe('true')

    await row(w, 'README.md').trigger('dblclick')
    await row(w, 'README.md').trigger('keydown', { key: 'Enter' })
    expect(w.emitted('open')).toHaveLength(2)
    await row(w, 'README.md').trigger('contextmenu')
    expect((w.emitted('context')![0][0] as Record<string, any>).node.path).toBe('README.md')
    // The explorer sends the intent and opens its read-only viewer, never a separate blob navigation.
    await settle()
    expect(requestsTo('/blob')).toHaveLength(0)
    await waitUntil(() => expect(document.body.querySelector('[data-test="file-viewer-text"]')?.textContent).toContain('read me'))
    const reads = requestsTo('/files/src-content')
    expect(reads.filter((request) => request.method === 'HEAD')).toHaveLength(2)
    expect(reads.some((request) => request.method === 'GET')).toBe(true)
    expect(reads.every((request) => request.query.path === 'README.md' && request.query.group_id === FLOW_A.groupId)).toBe(true)
  })

  it('finds by name inside the loaded tree, revealing ancestors, and shows a no-result state', async () => {
    const w = await mountExplorer()
    const before = apiFake.requests.length
    await w.get('[data-test="dfx-search-toggle"]').trigger('click')
    await w.get('[data-test="dfx-search-input"]').setValue('guide')
    expect(rowPaths(w)).toEqual(['docs', 'docs/guide.md'])
    await w.get('[data-test="dfx-search-input"]').setValue('zzz')
    expect(w.get('[data-test="dfx-empty"]').text()).toContain('"zzz"와 일치하는 파일이 없습니다.')
    await settle()
    expect(apiFake.requests.length).toBe(before)
    // Closing the finder clears the query.
    await w.get('[data-test="dfx-search-toggle"]').trigger('click')
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
  })

  it('follows the current Project of features/project when projectId is omitted', async () => {
    const w = await mountExplorerOfCurrentProject()
    expect(requestsTo(`/api/v1/projects/${PID}/git/groups/${FLOW_A.groupId}/tree`)).toHaveLength(1)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
  })
})

describe('Designer File Explorer — connection recovery', () => {
  it('recovers a failed tree, merges signals during loading, and leaves a healthy tree alone', async () => {
    const stream = projectEventFrames()
    server.tree = 'fail'
    const w = await mountExplorer()
    // The first open of the stream is no resync; every later open is.
    stream.open()
    expect(w.find('[data-test="dfx-load-error"]').exists()).toBe(true)
    server.tree = TREE
    const held = holdTree(server, FLOW_A.groupId)
    for (let i = 0; i < 3; i += 1) stream.reconnect()
    await settle()
    // The initial failed read already made its existing one retry.
    expect(requestsTo('/tree')).toHaveLength(3)
    held.release()
    await settle(3)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    stream.reconnect()
    await settle(3)
    expect(requestsTo('/tree')).toHaveLength(3)
  })

  it('retains a recovery signal received before the initial read fails, only once', async () => {
    const stream = projectEventFrames()
    server.tree = 'fail'
    const held = holdTree(server, FLOW_A.groupId)
    const w = await mountExplorer()
    stream.open()
    for (let i = 0; i < 3; i += 1) stream.reconnect()
    held.release()
    await settle(3)
    // Two loads, each with its existing one retry.
    expect(requestsTo('/tree')).toHaveLength(4)
    expect(w.find('[data-test="dfx-load-error"]').exists()).toBe(true)
    server.tree = TREE
    stream.reconnect()
    await settle(3)
    expect(rowPaths(w)).toContain('README.md')
  })

  it('drops a pending recovery when the panel is removed', async () => {
    const stream = projectEventFrames()
    server.tree = 'fail'
    const held = holdTree(server, FLOW_A.groupId)
    const w = await mountExplorer()
    stream.open()
    stream.reconnect()
    w.unmount()
    expect(stream.connections()).toEqual([])
    held.release()
    await settle(3)
    expect(requestsTo('/tree')).toHaveLength(2)
  })
})

describe('Designer File Explorer — loading / error / empty states', () => {
  it('blocks with an error on initial load failure and recovers on retry', async () => {
    server.tree = 'fail'
    const w = await mountExplorer()
    expect(w.find('[data-test="dfx-load-error"]').exists()).toBe(true)
    expect(w.find('[role="tree"]').exists()).toBe(false)
    server.tree = TREE
    await w.get('[data-test="dfx-retry"]').trigger('click')
    await settle(3)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
  })

  it('keeps the rendered tree when a refresh fails and reports it non-blockingly', async () => {
    const w = await mountExplorer()
    server.tree = 'fail'
    await w.get('[data-test="dfx-refresh"]').trigger('click')
    await settle(3)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    expect(w.find('[data-test="dfx-refresh-error"]').exists()).toBe(true)
    expect(w.find('[data-test="dfx-load-error"]').exists()).toBe(false)
    server.tree = TREE
    await w.get('[data-test="dfx-refresh-retry"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="dfx-refresh-error"]').exists()).toBe(false)
  })

  it('shows a loading state before the first answer', async () => {
    const held = holdTree(server, FLOW_A.groupId)
    const w = await mountExplorer()
    expect(w.find('.ui-loading-state').exists()).toBe(true)
    notifyGetRetry('/api/v1/projects/other/git/groups/other/tree')
    await settle()
    expect(w.text()).not.toContain('다시 연결하는 중')
    notifyGetRetry(`/api/v1/projects/${PID}/git/groups/${FLOW_A.groupId}/tree`)
    await settle()
    expect(w.text()).toContain('다시 연결하는 중')
    held.release()
    await settle(3)
    expect(w.find('.ui-loading-state').exists()).toBe(false)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
  })

  it('distinguishes no project, no Flow and an empty tree', async () => {
    const noProject = await mountExplorer({ projectId: null })
    expect(noProject.find('[data-test="dfx-no-project"]').exists()).toBe(true)
    const noFlow = await mountExplorer({ flow: null })
    expect(noFlow.find('[data-test="dfx-no-flow"]').exists()).toBe(true)
    expect(apiFake.requests).toEqual([])

    server.tree = []
    const empty = await mountExplorer()
    expect(empty.get('[data-test="dfx-empty"]').text()).toBe('이 플로우에 표시할 파일이 없습니다.')
  })

  it('never shows the previous Flow tree for a new Flow, and ignores a late answer for the old one', async () => {
    const w = await mountExplorer()
    const heldA = holdTree(server, FLOW_A.groupId)
    await w.get('[data-test="dfx-refresh"]').trigger('click')
    await w.setProps({ flow: FLOW_B })
    await settle(3)
    expect(rowPaths(w)).toEqual(['lib'])
    heldA.release()
    await settle(3)
    expect(rowPaths(w)).toEqual(['lib'])
  })
})
