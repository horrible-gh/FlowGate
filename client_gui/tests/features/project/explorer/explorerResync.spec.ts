import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { notifyGetRetry } from '@shared/requestRecovery'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import {
  TREE_ROUTE, listenedNames, mountExplorer, rawNode, serveTree, treeBody, treeReads,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { settle } from '@testkit/time/settle'

const NODES = [
  rawNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  rawNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
  rawNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer v0.2', number: '0001' }),
]

/** The live streams of one Project. */
const live = (stream: ReturnType<typeof projectEventFrames>, projectId: string) =>
  stream.connections().filter((connection) => connection.url.includes(`project=${projectId}`))

describe('ProjectExplorer — own resync', () => {
  it('subscribes to the current Project with a resync and hears only the Canvas changes without a subflow', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    await mountExplorer()
    expect(live(stream, 'p')).toHaveLength(1)
    expect(listenedNames(live(stream, 'p')[0])).toEqual(['graph_canvas_changed'])
  })

  it('(a) re-reads a failed first load on resync and the failure goes away', async () => {
    const stream = projectEventFrames()
    apiFake.on(TREE_ROUTE, serverError())
    const w = await mountExplorer()
    stream.open()
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(true)
    expect(treeReads()).toHaveLength(1)

    serveTree(NODES)
    stream.reconnect()
    await settle(3)

    expect(treeReads()).toHaveLength(2)
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(false)
    expect(w.findAll('[data-test="project-explorer-group"]').length).toBeGreaterThan(0)
  })

  it('(a) re-reads after a failed refresh on resync and the refresh warning goes away', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    const w = await mountExplorer()
    stream.open()
    apiFake.on(TREE_ROUTE, serverError())
    await w.find('[data-test="project-explorer-refresh"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(true)
    expect(w.text()).toContain('새로고침에 실패했습니다. 이전 목록을 표시합니다.')

    serveTree(NODES)
    stream.reconnect()
    await settle(3)

    expect(treeReads()).toHaveLength(3)
    expect(w.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(false)
    expect(w.text()).not.toContain('새로고침에 실패했습니다.')
  })

  it('(b) does nothing on resync while the tree is healthy', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    await mountExplorer()
    stream.open()
    expect(treeReads()).toHaveLength(1)

    stream.reconnect()
    await settle(3)
    stream.reconnect()
    await settle(3)

    expect(treeReads()).toHaveLength(1)
  })

  it('sends one GET when the Designer bumps refreshToken for the same resync', async () => {
    const stream = projectEventFrames()
    apiFake.on(TREE_ROUTE, serverError())
    const w = await mountExplorer({ projectId: 'p', refreshToken: 0 })
    stream.open()
    serveTree(NODES)

    // The Designer's resync handler runs first and bumps the token; then this part's resync arrives.
    void w.setProps({ refreshToken: 1 })
    stream.reconnect()
    await settle(3)

    expect(treeReads()).toHaveLength(2)
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(false)
  })

  it('a resync during an older read that then fails reads once more', async () => {
    const stream = projectEventFrames()
    const first = apiFake.hold()
    apiFake.on(TREE_ROUTE, first.reply)
    const w = await mountExplorer()
    stream.open()
    expect(w.find('[data-test="project-explorer-loading"]').exists()).toBe(true)

    stream.reconnect()
    stream.reconnect()
    await settle(3)
    expect(treeReads()).toHaveLength(1)

    serveTree(NODES)
    first.release(serverError())
    await settle(3)

    expect(treeReads()).toHaveLength(2)
    expect(w.find('[data-test="project-explorer-error"]').exists()).toBe(false)
  })

  it('a resync during an older read that then succeeds sends nothing more', async () => {
    const stream = projectEventFrames()
    const first = apiFake.hold()
    apiFake.on(TREE_ROUTE, first.reply)
    await mountExplorer()
    stream.open()
    stream.reconnect()
    await settle(3)

    first.release(apiFake.ok(treeBody(NODES)))
    await settle(3)

    expect(treeReads()).toHaveLength(1)
  })

  it('(c) re-subscribes when the Project changes and releases the previous subscription', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    const w = await mountExplorer()
    const before = live(stream, 'p')[0]

    await w.setProps({ projectId: 'q' })
    await settle(3)

    expect(before.closed).toBe(true)
    expect(live(stream, 'p')).toHaveLength(0)
    expect(live(stream, 'q')).toHaveLength(1)
  })

  it('(d) releases the subscription on unmount', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    const w = await mountExplorer()
    const subscribed = live(stream, 'p')[0]
    w.unmount()
    expect(subscribed.closed).toBe(true)
    expect(live(stream, 'p')).toHaveLength(0)
  })
})

describe('ProjectExplorer — Reconnecting…', () => {
  it('says reconnecting while the first load GET is re-sent', async () => {
    const first = apiFake.hold()
    apiFake.on(TREE_ROUTE, first.reply)
    const w = await mountExplorer()
    const loading = () => w.find('[data-test="project-explorer-loading"]').text()
    expect(loading()).toContain('프로젝트 구조를 불러오는 중...')

    notifyGetRetry('/api/v1/projects/p/groups/tree', { include_terminal: 'false' })
    await settle()
    expect(loading()).toContain('다시 연결하는 중…')

    first.release(apiFake.ok(treeBody(NODES)))
    await settle(3)
    expect(w.find('[data-test="project-explorer-loading"]').exists()).toBe(false)
    expect(w.text()).not.toContain('다시 연결하는 중…')
  })

  it('ignores a retry of another request', async () => {
    const first = apiFake.hold()
    apiFake.on(TREE_ROUTE, first.reply)
    const w = await mountExplorer()
    notifyGetRetry('/api/v1/projects/other/groups/tree')
    notifyGetRetry('/api/v1/documents', { project_id: 'p' })
    await settle()
    expect(w.find('[data-test="project-explorer-loading"]').text()).not.toContain('다시 연결하는 중…')
    first.release(apiFake.ok(treeBody(NODES)))
    await settle(3)
  })

  it('says reconnecting over the shown tree while a refresh GET is re-sent, in every locale', async () => {
    serveTree(NODES)
    const w = await mountExplorer()
    const second = apiFake.hold()
    apiFake.on(TREE_ROUTE, second.reply)
    await w.find('[data-test="project-explorer-refresh"]').trigger('click')
    await settle(3)
    expect(w.find('[data-test="project-explorer-reconnecting"]').exists()).toBe(false)

    notifyGetRetry('/api/v1/projects/p/groups/tree')
    await settle()
    const line = () => w.find('[data-test="project-explorer-reconnecting"]')
    expect(line().text()).toBe('다시 연결하는 중…')
    i18n.global.locale.value = 'en'
    await settle()
    expect(line().text()).toBe('Reconnecting…')
    i18n.global.locale.value = 'ja'
    await settle()
    expect(line().text()).toBe('再接続中…')

    second.release(apiFake.ok(treeBody(NODES)))
    await settle(3)
    expect(line().exists()).toBe(false)
  })
})
