/** Flow numbers in the display tree, the ids the search reads, and finding Flows by their display id (pure parts). */
import { describe, expect, it } from 'vitest'
import type { GroupTreeNode } from '@/features/project'
import {
  buildExplorerProject,
  filterExplorerProject,
  flowLabelOf,
  parseExplorerId,
} from '@/features/project/explorer/projectExplorerTree'

function n(partial: Partial<GroupTreeNode> & Pick<GroupTreeNode, 'id' | 'parentId' | 'kind' | 'label'>): GroupTreeNode {
  return { title: null, number: null, ...partial }
}

const TREE: GroupTreeNode[] = [
  n({ id: 'project:p', parentId: null, kind: 'project', label: 'Alpha' }),
  n({ id: 'module:p:ui', parentId: 'project:p', kind: 'module', label: 'ui', title: 'UI 개선' }),
  n({ id: 'p.ui.0001', parentId: 'module:p:ui', kind: 'group', label: 'Designer', number: '0001', flowLabel: 'F1' }),
  n({ id: 'p.ui.0012', parentId: 'module:p:ui', kind: 'group', label: 'Canvas', number: '0012' }),
  n({ id: 'p.ui.0103', parentId: 'module:p:ui', kind: 'group', label: 'Canvas', number: '0103', archivedAt: '2026-11-01' }),
  n({ id: 'module:p:core', parentId: 'project:p', kind: 'module', label: 'core', title: 'Core' }),
  n({ id: 'p.core.0001', parentId: 'module:p:core', kind: 'group', label: 'Engine', number: '0001' }),
]

const project = buildExplorerProject(TREE, 'project:p')!
const flowIds = (query: string, contextFlowId?: string | null) =>
  filterExplorerProject(project, query, { contextFlowId }).project?.groups.flatMap((g) => g.flows.map((f) => f.id)) ?? []

describe('Flow numbers in the display tree', () => {
  it('makes F + the number without leading zeros, the server rule', () => {
    expect(flowLabelOf('0077')).toBe('F77')
    expect(flowLabelOf('10000')).toBe('F10000')
    expect(flowLabelOf(null)).toBeNull()
    expect(flowLabelOf('x1')).toBeNull()
  })

  it('takes the server flow_label, else makes it from the number, and gives each Group its widest number', () => {
    const [ui, core] = project.groups
    expect(ui.flows.map((f) => f.label)).toEqual(['F1', 'F12', 'F103'])
    expect(core.flows.map((f) => f.label)).toEqual(['F1'])
    // F103 is four characters wide: every number column of that Group is four wide.
    expect(ui.flowLabelWidth).toBe(4)
    expect(core.flowLabelWidth).toBe(2)
    // The server's label wins over the number when both are there.
    const own = buildExplorerProject([TREE[0], TREE[1], n({ ...TREE[2], flowLabel: 'F9' })], 'project:p')!
    expect(own.groups[0].flows[0].label).toBe('F9')
  })
})

describe('parseExplorerId', () => {
  it.each([
    ['F77', { kind: 'flow', flowNo: 77 }],
    ['f0077', { kind: 'flow', flowNo: 77 }],
    ['77', { kind: 'flow', flowNo: 77, bare: true }],
    ['v02test.F77', { kind: 'flow', flowNo: 77, module: 'v02test' }],
    ['flowgate.v02test.F77', { kind: 'flow', flowNo: 77, project: 'flowgate', module: 'v02test' }],
    ['F77-12', { kind: 'card', flowNo: 77, cardNo: 12 }],
    ['F77-012', { kind: 'card', flowNo: 77, cardNo: 12 }],
    [' FLOWGATE.V02TEST.F77-12 ', { kind: 'card', flowNo: 77, cardNo: 12, project: 'flowgate', module: 'v02test' }],
    ['#12', { kind: 'local', cardNo: 12 }],
  ])('%s', (input, expected) => {
    expect(parseExplorerId(input)).toEqual(expected)
  })

  it('does not read names or stored ids as display ids', () => {
    for (const input of ['', 'Canvas', 'flowgate.v02test.0077', 'flowgate.v02test.0077.0003-T', 'F77-', 'F-12', 'gn_abc']) {
      expect(parseExplorerId(input), input).toBeNull()
    }
  })
})

describe('filterExplorerProject by number', () => {
  it('finds a Flow by F number, digits only, or leading zeros', () => {
    expect(flowIds('F12')).toEqual(['p.ui.0012'])
    expect(flowIds('12')).toEqual(['p.ui.0012'])
    expect(flowIds('f0001')).toEqual(['p.ui.0001', 'p.core.0001'])
    expect(filterExplorerProject(project, 'F12').idMatchIds).toEqual(['p.ui.0012'])
  })

  it('narrows by the module / project key the id carries', () => {
    expect(flowIds('ui.F1')).toEqual(['p.ui.0001'])
    expect(flowIds('p.core.f1')).toEqual(['p.core.0001'])
    expect(flowIds('q.ui.F1')).toEqual([])
    expect(flowIds('other.F1')).toEqual([])
  })

  it('shows the Flow of a card id, and the open Flow for #n', () => {
    expect(flowIds('F12-3')).toEqual(['p.ui.0012'])
    expect(flowIds('p.ui.F12-3')).toEqual(['p.ui.0012'])
    expect(flowIds('#3', 'p.ui.0012')).toEqual(['p.ui.0012'])
    expect(flowIds('#3')).toEqual([])
  })

  it('keeps the name search as it was', () => {
    expect(flowIds('canvas')).toEqual(['p.ui.0012', 'p.ui.0103'])
    expect(filterExplorerProject(project, 'canvas').idMatchIds).toEqual([])
    expect(flowIds('p.ui.0012')).toEqual([])
  })
})
