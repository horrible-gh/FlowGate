// the card edit commands of the Center session.
// - Copy / Cut / Paste: the cards' kind, title and card settings (AI roles, run settings) and the arrows between
//   them; never results, documents, card numbers, Hold / Discard, or a requirement card. Paste only on the Flow copied from:
//   new `tmp_` cards a little off the copied ones (one undo), saved by the draft save; their settings are written once
//   the save answers their keys. Cut = Copy + Delete.
// - Delete multiple cards: the deletable cards (no run lock, not protected, not running) as one edit (one undo).
// - Edit common settings: the values chosen written to each card through the card settings path; untouched fields stay.
import { shallowRef } from 'vue'
import { aiRolePayload, settingsNodeRead, settingsNodeWrite, type SettingsNode } from '@/features/document'
import { CARD_SETTINGS_FIELDS, cardSettingsIsSourcedField } from '../inspector/features/settings/cardSettingsModel'
import { CLIENT_KEY_PREFIX, type DraftNode } from './edit/draftModel'
import type { DraftController } from './edit/draftController'
import { sourceCardMark, WORK_PALETTE_ITEM, type FlowGraph, type FlowGraphNode } from './graph/flowGraph'
import type { FlowGraphSource } from './graph/flowGraphSource'
import { subflowRole } from './graph/subflow'
import type { FlowRunMarks } from './run/flowRunLock'
import { MULTI_CARD_SETTINGS_FIELDS, type CardEditTally, type DesignerCenterState, type MultiCardSettingsValues } from './centerSessionTypes'

export interface CenterCardEditDeps {
  readonly state: DesignerCenterState
  readonly source: FlowGraphSource
  readonly drafts: DraftController
  readyGraph(flowId: string): FlowGraph | null
  runMarks(flowId: string): FlowRunMarks
  isFlowReadOnly(flowId: string): boolean
  refreshFlow(flowId: string): void
  tellTally(kind: CardEditTally['kind'], done: number, skipped: number): void
  /** A discarded card's delete joins its neighbours (edit/cardRemoval.ts). */
  cardDiscarded(flowId: string, nodeId: string): boolean
}

interface SettingWrite {
  readonly field: string
  readonly value: unknown
}

interface CopiedCard {
  readonly from: string
  readonly node: Omit<DraftNode, 'key' | 'isNew'>
  readonly settings: Promise<SettingWrite[]>
}

interface CardClipboard {
  readonly flowId: string
  readonly cards: readonly CopiedCard[]
  readonly edges: ReadonlyArray<{ readonly source: string; readonly target: string }>
}

/** How far a paste puts the cards off the copied ones (Graph units), once more for each paste. */
const PASTE_OFFSET = 40
const COPIED_FIELDS: readonly string[] = [...new Set(Object.values(CARD_SETTINGS_FIELDS).flat())]
const ROLES = ['instruction', 'execution', 'review'] as const

// The three subflow cards are neither copied nor deleted with other cards: they stand for a whole inner Canvas.
const copyable = (node: FlowGraphNode) =>
  !!node.definition && subflowRole(node) === null && node.kind !== 'requirement' && node.definition.docType !== 'R'

/** The card's own values (its AI roles and the run settings it keeps), never its Hold / Discard. */
function copiedSettings(node: SettingsNode): SettingWrite[] {
  const writes: SettingWrite[] = []
  for (const role of ROLES) {
    const selected = node.aiRoles?.roles[role]?.selected
    if (selected) writes.push({ field: `${role}_role`, value: aiRolePayload(selected) })
  }
  for (const field of COPIED_FIELDS) {
    const facts = node.fields[field]
    // Copy only explicit times and counts. The server already applied the recipient's defaults.
    if (cardSettingsIsSourcedField(field)) {
      if (facts?.source === 'card') writes.push({ field, value: facts.value })
      continue
    }
    if (facts && facts.stored !== null && facts.stored !== undefined && facts.stored !== false) writes.push({ field, value: facts.value })
  }
  return writes
}

export function createCenterCardEdit(deps: CenterCardEditDeps) {
  const { state, source, drafts, readyGraph, runMarks, isFlowReadOnly, refreshFlow, tellTally, cardDiscarded } = deps
  const clipboard = shallowRef<CardClipboard | null>(null)
  let pasted = 0
  // `${flowId}\n${tmp key}` -> the settings its copied card had, written once the save answers the key.
  const pendingSettings = new Map<string, Promise<SettingWrite[]>>()

  const graphNode = (flowId: string, nodeId: string) => readyGraph(flowId)?.nodes.find((node) => node.id === nodeId) ?? null
  const stored = (flowId: string, nodeId: string) =>
    !source.isSample && !nodeId.startsWith(CLIENT_KEY_PREFIX) && !!graphNode(flowId, nodeId)?.definition

  function copyNodes(flowId: string, nodeIds: readonly string[]): boolean {
    const graph = readyGraph(flowId)
    if (!graph) return false
    const chosen = new Set(nodeIds)
    const nodes = graph.nodes.filter((node) => chosen.has(node.id) && copyable(node))
    if (!nodes.length) return false
    const keys = new Set(nodes.map((node) => node.id))
    clipboard.value = {
      flowId,
      cards: nodes.map((node) => ({
        from: node.id,
        node: {
          // the copy of a chat or pull card is an ordinary work card: neither made it.
          nodeType: node.definition!.nodeType, docType: node.definition!.docType, paletteItemId: sourceCardMark(node) ? WORK_PALETTE_ITEM : node.definition!.paletteItemId,
          label: node.title || node.definition!.label, assignee: node.definition!.assignee, kind: node.kind, x: node.x, y: node.y,
        },
        settings: stored(flowId, node.id) ? settingsNodeRead(flowId, node.id).then(copiedSettings, () => []) : Promise.resolve([]),
      })),
      edges: graph.edges
        .filter((edge) => edge.edgeClass !== 'reference' && keys.has(edge.source) && keys.has(edge.target))
        .map((edge) => ({ source: edge.source, target: edge.target })),
    }
    pasted = 0
    return true
  }

  function canPaste(flowId: string): boolean {
    return clipboard.value?.flowId === flowId && !isFlowReadOnly(flowId) && runMarks(flowId).lock === null
      && readyGraph(flowId)?.draft?.editable === true
  }

  function pasteNodes(flowId: string): boolean {
    const board = clipboard.value
    if (!board || !canPaste(flowId)) return false
    const shift = PASTE_OFFSET * (pasted + 1)
    const keys = drafts.paste(flowId, board.cards.map((card) => ({ from: card.from, node: { ...card.node, x: card.node.x + shift, y: card.node.y + shift } })), board.edges)
    if (!keys) return false
    pasted += 1
    for (const card of board.cards) if (keys[card.from]) pendingSettings.set(`${flowId}\n${keys[card.from]}`, card.settings)
    return true
  }

  /** The copied card's settings onto the stored card a paste made (each value in turn; a refused one is left as is). */
  async function writeCopied(flowId: string, nodeKey: string, settings: Promise<SettingWrite[]>) {
    const writes = await settings
    if (!writes.length) return
    try {
      let node = await settingsNodeRead(flowId, nodeKey)
      for (const write of writes) {
        if (!(write.field in node.fields) && !write.field.endsWith('_role')) continue
        try {
          node = await settingsNodeWrite(flowId, nodeKey, write.field, write.value, node.settingsVersion, node.context)
        } catch {
          // the card keeps its default
        }
      }
    } catch {
      return
    }
    refreshFlow(flowId)
  }

  /** A draft save answered keys: the pasted cards among them take their copied settings. */
  function keysAnswered(flowId: string, keyMap: Readonly<Record<string, string>>) {
    for (const [tmp, nodeKey] of Object.entries(keyMap)) {
      const settings = pendingSettings.get(`${flowId}\n${tmp}`)
      if (!settings) continue
      pendingSettings.delete(`${flowId}\n${tmp}`)
      void writeCopied(flowId, nodeKey, settings)
    }
  }

  function removeNodes(flowId: string, nodeIds: readonly string[]): { readonly done: number; readonly skipped: number } {
    const ids = [...new Set(nodeIds)]
    const graph = readyGraph(flowId)
    const marks = runMarks(flowId)
    const deletable = !graph || marks.lock !== null ? [] : ids.filter((id) => {
      const node = graph.nodes.find((candidate) => candidate.id === id)
      return !!node?.definition && subflowRole(node) === null && node.structureEditable === true && !marks.protectedNodeIds.has(id)
        && marks.nodeRuns.get(id)?.status !== 'running'
    })
    const done = deletable.length ? drafts.removeNodes(flowId, deletable, (id) => cardDiscarded(flowId, id)).length : 0
    tellTally('delete', done, ids.length - done)
    return { done, skipped: ids.length - done }
  }

  function cutNodes(flowId: string, nodeIds: readonly string[]): boolean {
    if (!copyNodes(flowId, nodeIds)) return false
    removeNodes(flowId, nodeIds)
    return true
  }

  let settingsSeq = 0

  function openMultiSettings(flowId: string, nodeIds: readonly string[]): boolean {
    const ids = [...new Set(nodeIds)]
    if (state.multiSettings?.running || isFlowReadOnly(flowId) || !ids.length) return false
    state.multiSettings = { seq: ++settingsSeq, flowId, nodeIds: ids, running: false }
    return true
  }

  /** The values onto one card; false when it takes none of them (a run, its lock, a refusal). */
  async function writeCard(flowId: string, nodeKey: string, writes: readonly SettingWrite[]): Promise<boolean> {
    if (!stored(flowId, nodeKey) || subflowRole(graphNode(flowId, nodeKey)) !== null) return false
    try {
      let node = await settingsNodeRead(flowId, nodeKey)
      if (node.locked || node.nodeRunning || node.settingsEditable === false) return false
      const own = writes.filter((write) => write.field in node.fields)
      if (!own.length) return false
      for (const write of own) node = await settingsNodeWrite(flowId, nodeKey, write.field, write.value, node.settingsVersion, node.context)
      return true
    } catch {
      return false
    }
  }

  async function applyMultiSettings(values: MultiCardSettingsValues): Promise<void> {
    const asked = state.multiSettings
    if (!asked || asked.running) return
    const writes = MULTI_CARD_SETTINGS_FIELDS.filter((field) => field in values).map((field) => ({ field, value: values[field] ?? null }))
    if (!writes.length) {
      state.multiSettings = null
      return
    }
    state.multiSettings = { ...asked, running: true }
    let done = 0
    for (const nodeId of asked.nodeIds) if (await writeCard(asked.flowId, nodeId, writes)) done += 1
    if (state.multiSettings?.seq === asked.seq) state.multiSettings = null
    if (done) refreshFlow(asked.flowId)
    tellTally('apply', done, asked.nodeIds.length - done)
  }

  function closeMultiSettings() {
    if (!state.multiSettings?.running) state.multiSettings = null
  }

  return {
    copyNodes,
    cutNodes,
    canPaste,
    pasteNodes,
    keysAnswered,
    removeNodes,
    openMultiSettings,
    applyMultiSettings,
    closeMultiSettings,
    /** A closed Flow: its pending settings and its window go. */
    forget(flowId: string) {
      for (const key of [...pendingSettings.keys()]) if (key.startsWith(`${flowId}\n`)) pendingSettings.delete(key)
      if (state.multiSettings?.flowId === flowId) state.multiSettings = null
    },
  }
}
