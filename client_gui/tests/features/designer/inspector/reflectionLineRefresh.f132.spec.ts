// F132: the card's 반영결과 line reads its summary again on a document decision. A stopped card's report approved
// from the panel is committed at the approval with no run movement, so the run-only refresh left "아직 커밋 없음".
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import ReflectionLine from '@/features/designer/inspector/features/taskCard/ReflectionLine.vue'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/designer/inspector/useInspectorResource'
import { prepareInspectorI18n } from './support/inspectorSupport'
import { installProjectEventStream, removeProjectEventStream, type ProjectEventStream } from './support/projectEventStream'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'

const http = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@shared/api', async original => ({ ...await original<typeof import('@shared/api')>(), getRequest: http.get }))

const node: FlowGraphNode = { id: 'gn_a', kind: 'task', title: 'A', docType: 'T', x: 0, y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'A', assignee: null, rootBound: false },
  cardDocuments: [] }
const graph: FlowGraph = { flowId: 'f', nodes: [node], edges: [], ownership: 'graph', viewMode: 'draft',
  draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null } }
const target = toInspectorTarget({ projectId: 'p', graph, node })!
const summary = (commits: number) => ({ data: { flow_id: 'f', node_key: 'gn_a', commit_count: commits, work_count: commits,
  revert_count: 0, file_count: commits ? 13 : 0, counts: { M: commits ? 9 : 0, A: commits ? 4 : 0, D: 0 },
  unrecorded_count: 0, missing_count: 0, store_available: true, revertible: true } })
const i18n = prepareInspectorI18n()
let wrapper: VueWrapper<any> | null = null
let stream: ProjectEventStream
let commits = 0
const openButton = () => wrapper!.get('[data-test="inspector-reflection-open"]')
const settle = async () => { await vi.advanceTimersByTimeAsync(INSPECTOR_REFRESH_COALESCE_MS + 1); await flushPromises() }

beforeEach(async () => {
  vi.useFakeTimers()
  stream = installProjectEventStream()
  vi.clearAllMocks()
  commits = 0
  http.get.mockImplementation(async () => summary(commits))
  wrapper = mount(ReflectionLine, { props: { target, editable: true }, global: { plugins: [i18n, createPinia()] } })
  await flushPromises()
  stream.open()
})
afterEach(() => { wrapper?.unmount(); wrapper = null; removeProjectEventStream(); vi.useRealTimers() })

describe('F132 reflection line refresh', () => {
  it('reads the summary again when a document of the Flow is decided, with no run movement', async () => {
    expect(http.get).toHaveBeenCalledTimes(1)
    expect(openButton().attributes('disabled')).toBeDefined()
    commits = 1
    stream.emit('doc_review_status_changed', { groupId: 'f', docId: 'doc_report' })
    await settle()
    expect(http.get).toHaveBeenCalledTimes(2)
    expect(openButton().attributes('disabled')).toBeUndefined()
  })
  it('reads again on the canvas event the server sends after the approval commit', async () => {
    commits = 1
    stream.emit('graph_canvas_changed', { groupId: 'f', payload: { flow_id: 'f', reason: 'documents' } })
    await settle()
    expect(http.get).toHaveBeenCalledTimes(2)
    expect(openButton().attributes('disabled')).toBeUndefined()
  })
  it('ignores another Flow', async () => {
    stream.emit('doc_review_status_changed', { groupId: 'elsewhere', docId: 'doc_report' })
    stream.emit('graph_canvas_changed', { groupId: 'elsewhere', payload: { flow_id: 'elsewhere', reason: 'documents' } })
    await settle()
    expect(http.get).toHaveBeenCalledTimes(1)
  })
})
