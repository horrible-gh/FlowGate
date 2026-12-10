import { describe, expect, it } from 'vitest'
import { inspectorRegistry, registrationApplies, registrationViolations } from '@/features/designer/inspector/inspectorRegistry'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { inspectorCardNodeKey, inspectorSettingsKind, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, probePart, registration, registrationModules, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const PART = probePart('part')
const graphTest = targetOf(SELECTIONS.graph)
const v01Step = targetOf(SELECTIONS.sequenceNoDocument)

/** A Graph card of a node type / document type, just placed (no document, no run). */
const card = (nodeType: string, docType: string | null, fields: Partial<InspectorTarget> = {}): InspectorTarget => ({
  ...graphTest,
  nodeId: `gn_${nodeType}_${docType ?? 'none'}`,
  docId: null,
  docType,
  cardKind: 'other',
  nodeType,
  cardDocType: docType,
  nodeRun: null,
  ...fields,
})

const entry = (key: string) => inspectorRegistry.entries.find((item) => item.key === key)!
const SETTINGS_PARTS = ['settings', 'requirementSettings', 'testRunSettings', 'checkSettings']
const partsOf = (target: InspectorTarget) => inspectorRegistry.entries.filter((item) => SETTINGS_PARTS.includes(item.key) && registrationApplies(item, target)).map((item) => item.key)

describe('inspector settings kind of a target', () => {
  it.each([
    ['document', 'N', 'run'],
    ['document', 'T', 'run'],
    ['document', 'T2', 'run'],
    ['document', 'D', 'run'],
    ['document', 'P', 'run'],
    ['document', 'L', 'run'],
    ['document', 'DB', 'run'],
    ['document', 'TS', 'test'],
    ['document', 'R', 'requirement'],
    ['document', 'B', 'requirement'],
    ['gate', null, 'check'],
    ['custom', null, 'run'],
    // a Graph work plan card keeps the plan settings.
    ['document', 'WP', 'plan'],
    ['document', 'NR', null],
    ['document', 'TR', null],
    ['document', 'XYZ', null],
    ['start', null, null],
  ] as const)('a Graph %s card of type %s has %s settings (the server card kind)', (nodeType, docType, kind) => {
    expect(inspectorSettingsKind(card(nodeType, docType))).toBe(kind)
  })

  it('a Graph card keeps its kind whatever its state: just placed, running, done, in a revision', () => {
    for (const fields of [{}, { nodeRun: graphTest.nodeRun }, { docId: 'x.0001-T', docReviewStatus: 'approved' }, { readOnly: 'revision' as const }]) {
      expect(inspectorSettingsKind(card('document', 'T', fields))).toBe('run')
    }
  })

  it('a done card is read by its own type, not by the result it bound (the server keeps its settings by the card)', () => {
    for (const [own, result, kind] of [['N', 'NR', 'run'], ['T', 'TR', 'run'], ['T2', 'TR2', 'run'], ['TS', 'TSR', 'test']] as const) {
      expect(inspectorSettingsKind(card('document', own, { docType: result, docId: `x.0009-${result}` }))).toBe(kind)
    }
  })

  it('a v0.1 node has run or test settings only as a sequence step; requirement and check always', () => {
    expect(inspectorSettingsKind(v01Step)).toBe('run')
    expect(inspectorSettingsKind({ ...v01Step, slot: null })).toBeNull()
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'test' })).toBe('test')
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'test', slot: null })).toBeNull()
    // a v0.1 Flow's work plan Node has no store (only a Graph WP card keeps plan settings).
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'plan' })).toBeNull()
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'plan', slot: null })).toBeNull()
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'requirement', slot: null })).toBe('requirement')
    expect(inspectorSettingsKind({ ...v01Step, cardKind: 'check', slot: null })).toBe('check')
  })

  it('the stored card key is a Graph card’s node key, never a tmp card or a node without a definition', () => {
    expect(inspectorCardNodeKey(card('document', 'T'))).toBe('gn_document_T')
    expect(inspectorCardNodeKey(card('document', 'T', { nodeId: 'tmp_1' }))).toBeNull()
    expect(inspectorCardNodeKey(v01Step)).toBeNull()
    expect(inspectorCardNodeKey(null)).toBeNull()
  })
})

describe('settingsKinds (registry condition)', () => {
  it('a registration applies only to nodes of its settings kinds; absent or empty means every node', () => {
    const only = registration({ key: 'a', order: 1, requiresDocument: false, settingsKinds: ['check'], headerMeta: PART })
    expect(registrationApplies(only, card('gate', null))).toBe(true)
    expect(registrationApplies(only, card('document', 'T'))).toBe(false)
    expect(registrationApplies(only, card('document', 'WP'))).toBe(false)
    for (const settingsKinds of [undefined, []]) {
      expect(registrationApplies(registration({ key: 'a', order: 1, requiresDocument: false, settingsKinds, headerMeta: PART }), card('document', 'WP'))).toBe(true)
    }
  })

  it('an unknown kind is a contract violation naming the folder', () => {
    const modules = registrationModules([registration({ key: 'a', order: 1, headerMeta: PART, settingsKinds: ['run', 'deploy' as never] })])
    expect(registrationViolations(modules)).toEqual(["features/a: settingsKinds has unknown value 'deploy'"])
  })

  it('the four settings parts declare their kinds', () => {
    expect(entry('settings').settingsKinds).toEqual(['run', 'test', 'plan'])
    expect(entry('testRunSettings').settingsKinds).toEqual(['test'])
    expect(entry('requirementSettings').settingsKinds).toEqual(['requirement'])
    expect(entry('checkSettings').settingsKinds).toEqual(['check'])
  })

  it.each([
    ['research', 'document', 'N', ['settings']],
    ['task', 'document', 'T', ['settings']],
    ['reflection', 'document', 'T2', ['settings']],
    ['design', 'document', 'D', ['settings']],
    ['DB design', 'document', 'DB', ['settings']],
    ['custom', 'custom', null, ['settings']],
    ['test', 'document', 'TS', ['settings', 'testRunSettings']],
    ['requirement', 'document', 'R', ['requirementSettings']],
    ['bug', 'document', 'B', ['requirementSettings']],
    ['check gate', 'gate', null, ['checkSettings']],
    // the settings tab draws the WP card's switch and run block.
    ['work plan', 'document', 'WP', ['settings']],
  ] as const)('a just placed %s card gets its settings parts', (_name, nodeType, docType, parts) => {
    expect(partsOf(card(nodeType, docType))).toEqual(parts)
    // in every ownership, done or not
    expect(partsOf(card(nodeType, docType, { ownership: 'unassigned' }))).toEqual(parts)
    expect(partsOf(card(nodeType, docType, { canvasState: 'done', docId: 'x.0001-X' }))).toEqual(parts)
  })

  // The Canvas hands a done card its run's result as the bound document (graph_projector: node_run.result_doc_id).
  it.each([
    ['research', 'research', 'N', 'NR', ['settings']],
    ['task', 'task', 'T', 'TR', ['settings']],
    ['reflection', 'task', 'T2', 'TR2', ['settings']],
    ['test', 'test', 'TS', 'TSR', ['settings', 'testRunSettings']],
  ] as const)('a done %s card whose run bound its result keeps its settings parts', (_name, kind, own, result, parts) => {
    const done: FlowGraphNode = {
      id: `gn_done_${own}`,
      kind,
      title: '완료',
      state: 'done',
      docType: own,
      x: 0,
      y: 0,
      definition: { nodeType: 'document', docType: own, paletteItemId: null, label: '완료', assignee: null, rootBound: false },
      document: { docId: `flowgate.v02.0049.0009-${result}`, typeCode: result, seq: 9, title: '완료', docReviewStatus: 'approved', status: 'closed', supersedes: [] },
      slot: null,
      nodeRun: { status: 'completed', openedAt: '2026-10-09T01:00:00Z', finishedAt: '2026-10-09T01:20:00Z', resultDocId: `flowgate.v02.0049.0009-${result}` },
    }
    const target = targetOf({ ...SELECTIONS.graph, node: done })
    expect(target).toMatchObject({ docType: result, cardDocType: own })
    expect(inspectorSettingsKind(target)).not.toBeNull()
    expect(partsOf(target)).toEqual(parts)
  })
})
