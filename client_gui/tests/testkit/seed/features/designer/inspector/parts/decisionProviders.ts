// The card parts that draw decision rows (design, gate, requirement, work plan, test spec) on one card of a Graph draft, with the
// decision read of that card: the documents of its slots, revision 2, decision version 7, both actions allowed.
import type { VueWrapper } from '@vue/test-utils'
import type { Component } from 'vue'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { CARD_SETTINGS_ROUTE, cardSettingsBody } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { decisionBody, decisionServer, type DecisionServer } from '@testkit/seed/features/designer/inspector/parts/decisionServer'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export const decisionProviderFlow = 'f_provider'
export const decisionProviderNode = 'gn_provider'

/** The document of a slot: the scenario of a test card is the document of its instruction slot. */
const documentOf = (slot: string): string => `doc_${slot === 'scenario' ? 'instruction' : slot}`

/** A card of the given document type whose lines are the given slots (a `custom` node when asked), as a target of a Graph draft. */
export function decisionProviderTarget(type: string, slots: readonly string[], custom = false): InspectorTarget {
  const cardDocuments: FlowGraphCardDocument[] = slots.map((slot) => ({
    slot,
    docId: documentOf(slot),
    docType: type,
    author: 'run',
    title: slot,
    status: 'open',
    docReviewStatus: null,
  }))
  const node: FlowGraphNode = {
    id: decisionProviderNode,
    kind: custom ? 'custom' : 'task',
    title: 'Provider',
    docType: type,
    x: 0,
    y: 0,
    definition: { nodeType: custom ? 'custom' : 'document', docType: type, paletteItemId: null, label: 'Provider', assignee: null, rootBound: false },
    cardDocuments,
  }
  const graph: FlowGraph = {
    flowId: decisionProviderFlow,
    nodes: [node],
    edges: [],
    ownership: 'graph',
    viewMode: 'draft',
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  }
  return toInspectorTarget({ projectId: 'p_provider', graph, node })!
}

/**
 * The server of that card: the decision read names the document of every slot but the scenario and the delegation, which are
 * decided through another slot or not at all. Every other read is not found, but the card settings (the instruction is used).
 */
export function decisionProviderServer(slots: readonly string[]): DecisionServer {
  answerReadsNotFound()
  apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(cardSettingsBody()))
  const body = decisionBody(slots, decisionProviderFlow, decisionProviderNode, 7)
  for (const slot of slots) {
    body.documents[slot].doc_id = documentOf(slot)
    body.documents[slot].revision_no = 2
  }
  delete body.documents.scenario
  delete body.documents.delegation
  return decisionServer(body)
}

/** Mount a card part on a target with the project stream faked and wait until its reads are answered. */
export async function decisionMountProvider(component: Component, target: InspectorTarget): Promise<VueWrapper> {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(component, {
    props: { target },
    provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined } },
  })
  frames.open()
  await settle(2)
  return wrapper
}
