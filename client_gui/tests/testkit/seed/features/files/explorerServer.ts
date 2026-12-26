// A fake project server (Git status, Flow tree, changes, AI activity) and the mount helpers of the Flow File Explorer specs.
import { defineComponent, h } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { DesignerFileExplorer } from '@/features/files'
import { useProjectStore, type FlowRef, type Project } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

export const PID = 'demo'
export const FLOW_A: FlowRef = { groupId: 'demo.v02.0001', name: '로그인 오류 수정', branch: 'flow-0001' }
export const FLOW_B: FlowRef = { groupId: 'demo.v02.0002', name: '검색 개선', branch: 'flow-0002' }

export interface RawNode {
  id: string
  parent_id: string | null
  type: 'folder' | 'file'
  name: string
  label: string
  path: string
  permissions: string[]
}

export function node(path: string, type: 'folder' | 'file' = 'file'): RawNode {
  const segs = path.split('/')
  const parent = segs.slice(0, -1).join('/')
  return { id: `n:${path}`, parent_id: parent ? `n:${parent}` : null, type, name: segs[segs.length - 1], label: segs[segs.length - 1], path, permissions: ['read', 'write'] }
}

export const TREE: RawNode[] = [
  node('src', 'folder'),
  node('src/app.ts'),
  node('src/util.ts'),
  node('src/new.ts'),
  node('docs', 'folder'),
  node('docs/guide.md'),
  node('README.md'),
]

export type Outcome<T> = T | 'fail'

export interface ChangesAnswer {
  base_branch: string | null
  changes: { path: string; status: string }[]
  merged?: boolean
}

/** What the fake server answers now. A test changes these fields; every reply reads them when the request arrives. */
export interface ExplorerServer {
  /** The stored Project Base (git config base_branch); 'fail' = the Git status read fails. */
  base: Outcome<string | null>
  /** The Flow's parent branch, which `against=work_base` compares with. */
  parent: string
  /** 'legacy' = a server that predates base_branch_configured. */
  statusShape?: 'current' | 'legacy'
  slots: { group_id: string; writable?: boolean }[]
  tree: Outcome<RawNode[]>
  /** What `/changes` answers against the parent branch (undefined = the request did not ask for it). */
  changes: (parent: string | undefined) => Outcome<ChangesAnswer>
  /** A refusal `/changes` gives instead. */
  changesError: Reply | null
  /** Fields the `/diff` answer carries instead of its own. */
  diffAnswer: Record<string, unknown>
  active: Outcome<boolean>
  /** Tree reads of a Flow wait for the hold of its group. */
  treeHolds: Record<string, Hold>
  changesHold: Hold | null
}

export function defaultChanges(parent: string | undefined): ChangesAnswer {
  return {
    base_branch: parent ?? 'recorded-floor',
    changes: [
      { path: 'src/app.ts', status: 'M' },
      { path: 'src/new.ts', status: '?' },
      { path: 'docs/old.md', status: 'D' },
    ],
  }
}

function groupOf(request: RecordedRequest): string {
  return decodeURIComponent(/\/git\/groups\/([^/]+)\//.exec(request.path)?.[1] ?? '')
}

function treeReply(server: ExplorerServer, groupId: string): Reply {
  if (server.tree === 'fail') return serverError()
  const nodes = groupId === FLOW_B.groupId ? [node('lib', 'folder'), node('lib/search.ts')] : server.tree
  return apiFake.ok({ data: { branch: 'flow', commit: 'c0ffee', nodes } })
}

const askedParent = (server: ExplorerServer, request: RecordedRequest) =>
  (request.query.against === 'work_base' ? server.parent : undefined)

function changesReply(server: ExplorerServer, groupId: string, parent: string | undefined): Reply {
  if (server.changesError) return server.changesError
  const answer = server.changes(parent)
  if (answer === 'fail') return serverError()
  return apiFake.ok({ data: { group_id: groupId, branch: 'flow', commit: 'c0ffee', merged: false, ...answer } })
}

function statusReply(server: ExplorerServer): Reply {
  if (server.base === 'fail') return serverError()
  // Same shape as the server's project Git status: an unset or blank stored Base is reported as its legacy "main"
  // fallback, flagged by base_branch_configured=false.
  const stored = (server.base ?? '').trim()
  const status: Record<string, unknown> = { enabled: true, base_branch: stored || 'main', slots: server.slots }
  if (server.statusShape !== 'legacy') status.base_branch_configured = stored !== ''
  return apiFake.ok({ ok: true, status })
}

/** Register the four reads of the explorer and return the state that drives their answers. */
export function serveExplorer(): ExplorerServer {
  const server: ExplorerServer = {
    base: 'main',
    parent: 'feature/v0.2',
    slots: [{ group_id: FLOW_A.groupId, writable: true }, { group_id: FLOW_B.groupId, writable: true }],
    tree: TREE,
    changes: defaultChanges,
    changesError: null,
    diffAnswer: {},
    active: false,
    treeHolds: {},
    changesHold: null,
  }
  apiFake.on('GET /api/v1/projects/:project/git/status', () => statusReply(server))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/tree', (request) => {
    const group = groupOf(request)
    return server.treeHolds[group]?.reply ?? treeReply(server, group)
  })
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/changes', (request) => server.changesHold?.reply
    ?? changesReply(server, groupOf(request), askedParent(server, request)))
  // The read-only viewer checks size and reads the file in the current Flow.
  apiFake.on('HEAD /api/v1/projects/:project/files/src-content', apiFake.ok('', 200, { 'content-length': '8' }))
  apiFake.on('GET /api/v1/projects/:project/files/src-content', apiFake.ok('read me\n', 200, { 'content-type': 'text/plain' }))
  apiFake.on('GET /api/v1/projects/:project/git/groups/:group/diff', (request) => {
    const changeSet = server.changes(askedParent(server, request))
    if (changeSet === 'fail') return serverError()
    const entry = changeSet.changes.find((change) => change.path === request.query.path)
    if (!entry) return notFound()
    const status = entry.status === '?' ? 'A' : entry.status
    const side = (exists: boolean, content: string) => ({ exists, binary: false, truncated: false, size: content.length, content: exists ? content : '' })
    return apiFake.ok({ data: {
      group_id: groupOf(request), branch: 'flow', commit: 'c0ffee', base_branch: changeSet.base_branch,
      path: entry.path, status, old: side(status !== 'A', 'old\n'), new: side(status !== 'D', 'new\n'),
      merged: request.query.merged === 'true', ...server.diffAnswer,
    } })
  })
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => server.active === 'fail'
    ? serverError()
    : apiFake.ok({ ok: true, active: server.active, group_id: request.query.group_id }))
  return server
}

/** Hold the tree reads of one Flow until `release`, which answers them from the server state of that moment. */
export function holdTree(server: ExplorerServer, groupId: string): { release: () => void } {
  const hold = apiFake.hold()
  server.treeHolds[groupId] = hold
  return {
    release: () => {
      delete server.treeHolds[groupId]
      hold.release(treeReply(server, groupId))
    },
  }
}

/** Hold the change list reads of Flow A until `release`, which answers them against its parent branch. */
export function holdChanges(server: ExplorerServer): { release: () => void } {
  const hold = apiFake.hold()
  server.changesHold = hold
  return {
    release: () => {
      server.changesHold = null
      hold.release(changesReply(server, FLOW_A.groupId, server.parent))
    },
  }
}

/** The requests sent so far whose path contains `fragment`. */
export const requestsTo = (fragment: string): RecordedRequest[] => apiFake.requests.filter((request) => request.path.includes(fragment))

/** Mount the explorer on Project demo and Flow A (props override) and wait for its first reads. */
export async function mountExplorer(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const { wrapper } = await mountApp(DesignerFileExplorer, { props: { projectId: PID, flow: FLOW_A, ...props } })
  await settle(3)
  return wrapper
}

const CurrentProjectHost = defineComponent({
  setup() {
    const store = useProjectStore()
    const project: Project = { id: PID, name: 'Demo', description: '', color: null, isActive: true, createdAt: null, updatedAt: null, modules: [] }
    store.projects = [project]
    store.setCurrentProject(project)
    return () => h(DesignerFileExplorer, { flow: FLOW_A })
  },
})

/** Mount the explorer without a projectId prop, so it follows the current Project of the project store. */
export async function mountExplorerOfCurrentProject(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(CurrentProjectHost)
  await settle(3)
  return wrapper
}

export const rowPaths = (w: VueWrapper) =>
  w.findAll('[data-test="dfx-folder-row"],[data-test="dfx-file-row"]').map((r) => r.attributes('data-path'))
export const row = (w: VueWrapper, path: string) => w.find(`[data-path="${path}"]`)
export const badges = (w: VueWrapper) => w.findAll('[data-test="dfx-status"]').map((b) => b.text())

export async function expand(w: VueWrapper, path: string): Promise<void> {
  await row(w, path).trigger('click')
}
