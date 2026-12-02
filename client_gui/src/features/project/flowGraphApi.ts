// S3+S4 — Graph saver transport (features/project): the Graph
// definition API of P0008 §5 / §6 — read the definition, save the draft (whole replacement),
// validate it and confirm it. snake_case stays inside this file; every request carries this
// tab's `x-canvas-client-id` (flowCanvasApi.ts) so the SSE events it causes are told apart.
//
// A refused request rejects with a FlowGraphApiError: `code` / `params` are the server's
// `error.code` / `error.params` (P0008 §1.3), `message` is safe to show. The Designer branches on
// `code` only (draft_version_conflict, graph_validation_failed, flow_owned_by_v01, ...).

import { getRequest, postRequest, putRequest } from '@shared/api'
import {
  answeredCanvasDraft,
  canvasHeaders,
  markUnansweredCanvasWrite,
  num,
  str,
  toAssignee,
  toCardDocuments,
  toOwnership,
  wrapError,
  type Raw,
} from './flowCanvasApi'
import type {
  FlowGraphConfirmResult,
  FlowGraphDefinition,
  FlowGraphDefinitionEdge,
  FlowGraphDefinitionNode,
  FlowGraphDraftInput,
  FlowGraphDraftSaveResult,
  FlowGraphIssue,
  FlowGraphValidation,
} from './types'

/** Only correlation IDs supplied by the server; a Canvas client ID is never a request ID. */
export function serverRequestIdOf(response: { headers?: unknown; data?: Raw } | null | undefined): string | null {
  const headers = response?.headers as Record<string, unknown> & { get?: (name: string) => unknown } | undefined
  const values = [headers?.get?.('x-request-id'), headers?.['x-request-id'], headers?.['X-Request-ID'],
    headers?.get?.('x-correlation-id'), headers?.['x-correlation-id'], response?.data?.error?.request_id, response?.data?.request_id]
  return values.find((v): v is string => typeof v === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(v)
    && !/bearer|authorization|cookie|secret|password|token/i.test(v)) ?? null
}

export class FlowGraphApiError extends Error {
  readonly serverRequestId: string | null
  readonly code: string | null
  readonly params: Record<string, unknown>
  readonly status: number | null
  /** The structure / root binding issues of a `graph_validation_failed` refusal, else []. */
  readonly issues: FlowGraphIssue[]

  constructor(message: string, code: string | null, params: Record<string, unknown>, status: number | null, cause: unknown, serverRequestId: string | null = null) {
    super(message)
    this.name = 'FlowGraphApiError'
    this.code = code
    this.params = params
    this.status = status
    this.serverRequestId = serverRequestId
    const raw = code === 'graph_validation_failed' ? params.issues : null
    this.issues = Array.isArray(raw) ? raw.filter((i) => i && typeof i === 'object').map((i) => toIssue(i as Raw)) : []
    ;(this as Error & { cause?: unknown }).cause = cause
  }
}

/** A refused request -> FlowGraphApiError (the server's envelope code / params). Also the run transport's (flowRunApi.ts). */
export function toGraphError(error: unknown, fallback: string): FlowGraphApiError {
  if (error instanceof FlowGraphApiError) return error
  const response = (error as { response?: { status?: number; data?: Raw; headers?: unknown } } | null)?.response
  const envelope = response?.data?.error
  const code = envelope && typeof envelope.code === 'string' ? envelope.code : null
  const params = envelope && envelope.params && typeof envelope.params === 'object' ? { ...envelope.params } : {}
  const message = envelope && typeof envelope.message === 'string' && envelope.message
    ? envelope.message
    : wrapError(error, fallback).message
  return new FlowGraphApiError(message, code, params, typeof response?.status === 'number' ? response.status : null, error, serverRequestIdOf(response))
}

const graphPath = (flowId: string) => `/api/v1/flows/${encodeURIComponent(flowId)}/graph`

const strings = (value: unknown): string[] => (Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [])

export function toIssue(raw: Raw): FlowGraphIssue {
  return {
    code: String(raw.code ?? ''),
    ruleRef: str(raw.rule_ref),
    structure: str(raw.structure),
    nodeKeys: strings(raw.node_keys),
    edgeIds: strings(raw.edge_ids),
    message: str(raw.message) ?? '',
  }
}

function toDefinitionNode(raw: Raw): FlowGraphDefinitionNode {
  return {
    nodeKey: String(raw.node_key),
    nodeType: String(raw.node_type ?? 'document'),
    docType: str(raw.doc_type),
    paletteItemId: str(raw.palette_item_id),
    label: str(raw.label) ?? '',
    assignee: toAssignee(raw.assignee),
    // every node of the draft and the revision says whether its card is held.
    ...(typeof raw.hold === 'boolean' ? { hold: raw.hold } : {}),
  }
}

function toDefinitionEdge(raw: Raw): FlowGraphDefinitionEdge {
  return { edgeId: String(raw.edge_id), source: String(raw.source), target: String(raw.target) }
}

function toDefinitionPart(raw: Raw | null | undefined) {
  return {
    nodes: Array.isArray(raw?.nodes) ? raw!.nodes.map(toDefinitionNode) : [],
    edges: Array.isArray(raw?.edges) ? raw!.edges.map(toDefinitionEdge) : [],
  }
}

export function toFlowGraphDefinition(raw: Raw): FlowGraphDefinition {
  const draft = raw.draft && typeof raw.draft === 'object' ? raw.draft : null
  const latest = raw.latest_revision && typeof raw.latest_revision === 'object' ? raw.latest_revision : null
  return {
    flowId: String(raw.flow_id),
    ownership: toOwnership(raw.ownership),
    draft: draft ? { draftVersion: num(draft.draft_version) ?? 0, ...toDefinitionPart(draft) } : null,
    latestRevision: latest ? { revisionNo: num(latest.revision_no) ?? 0, ...toDefinitionPart(latest) } : null,
    policies: raw.policies && typeof raw.policies === 'object' ? { ...raw.policies } : {},
  }
}

/** GET /api/v1/flows/{flowId}/graph — draft, latest revision and policy slots. */
export async function fetchFlowGraph(flowId: string): Promise<FlowGraphDefinition> {
  try {
    const response = await getRequest<Raw>(graphPath(flowId), {}, canvasHeaders())
    return toFlowGraphDefinition(response.data ?? {})
  } catch (error) {
    throw toGraphError(error, 'Failed to load the flow graph.')
  }
}

/** PUT /api/v1/flows/{flowId}/graph/draft — replaces the whole draft (P0008 S3-1). */
export async function saveFlowGraphDraft(flowId: string, input: FlowGraphDraftInput): Promise<FlowGraphDraftSaveResult> {
  try {
    const response = await putRequest<Raw>(`${graphPath(flowId)}/draft`, {
      draft_version: input.draftVersion,
      nodes: input.nodes.map((n) => ({
        node_key: n.nodeKey,
        client_key: n.clientKey,
        node_type: n.nodeType,
        doc_type: n.docType,
        palette_item_id: n.paletteItemId,
        label: n.label,
        assignee: n.assignee ? { kind: n.assignee.kind, user_id: n.assignee.userId, provider_id: n.assignee.providerId } : null,
      })),
      edges: input.edges.map((e) => ({
        edge_id: e.edgeId, client_key: e.clientKey, source: e.source, target: e.target, condition: null,
      })),
    }, canvasHeaders())
    const data = response.data ?? {}
    const keyMap: Record<string, string> = {}
    for (const [k, v] of Object.entries(data.key_map ?? {})) if (typeof v === 'string') keyMap[k] = v
    // the saved draft nodes' card lines, so a placed card shows them at once.
    const lines = data.card_documents
    const cardDocuments = lines && typeof lines === 'object' && !Array.isArray(lines)
      ? Object.fromEntries(Object.entries(lines as Raw).map(([key, value]) => [key, toCardDocuments(value)]))
      : null
    const draftVersion = num(data.draft_version) ?? input.draftVersion + 1
    answeredCanvasDraft(flowId, draftVersion)
    return {
      draftVersion,
      keyMap,
      removedNodeKeys: strings(data.removed_node_keys),
      removedEdgeIds: strings(data.removed_edge_ids),
      ...(cardDocuments ? { cardDocuments } : {}),
    }
  } catch (error) {
    // no answer (e.g. the 30 s timeout) — the server may still store this draft (as the next version).
    if ((wrapError(error, '') as Error & { network?: boolean }).network) {
      markUnansweredCanvasWrite(flowId, { kind: 'draft', draftVersion: input.draftVersion + 1 })
    }
    throw toGraphError(error, 'Failed to save the flow graph draft.')
  }
}

/** POST /api/v1/flows/{flowId}/graph/draft/validate — checks only, writes nothing (S3-5). */
export async function validateFlowGraphDraft(flowId: string, draftVersion: number): Promise<FlowGraphValidation> {
  try {
    const response = await postRequest<Raw>(`${graphPath(flowId)}/draft/validate`, { draft_version: draftVersion }, canvasHeaders())
    const data = response.data ?? {}
    const preview = data.root_binding_preview
    return {
      draftVersion: num(data.draft_version) ?? draftVersion,
      confirmable: data.confirmable === true,
      issues: Array.isArray(data.issues) ? data.issues.map(toIssue) : [],
      rootBindingPreview: preview && typeof preview.status === 'string'
        ? { status: preview.status, nodeKey: str(preview.node_key), docId: str(preview.doc_id), reason: str(preview.reason) }
        : null,
    }
  } catch (error) {
    throw toGraphError(error, 'Failed to validate the flow graph draft.')
  }
}

/** POST /api/v1/flows/{flowId}/graph/revisions — confirms the draft (S4-1~S4-7). */
export async function confirmFlowGraphRevision(
  flowId: string,
  draftVersion: number,
  baseRevisionNo: number | null,
): Promise<FlowGraphConfirmResult> {
  try {
    const response = await postRequest<Raw>(`${graphPath(flowId)}/revisions`, {
      draft_version: draftVersion,
      base_revision_no: baseRevisionNo,
    }, canvasHeaders())
    const data = response.data ?? {}
    const binding = data.root_binding ?? {}
    return {
      revisionNo: num(data.revision_no) ?? 0,
      ownership: toOwnership(data.ownership),
      rootBinding: {
        status: String(binding.status ?? 'not_needed'),
        nodeKey: str(binding.node_key),
        docId: str(binding.doc_id),
        boundAtRevisionNo: num(binding.bound_at_revision_no),
      },
      retiredNodeKeys: strings(data.retired_node_keys),
    }
  } catch (error) {
    throw toGraphError(error, 'Failed to confirm the flow graph.')
  }
}

/**
 * F116-5: PUT /api/v1/flows/{flowId}/graph/lines/mainline (F116-2) — which arrow of a branch card continues its line
 * (`target` null: back to the default, the arrow connected first). The lines not pinned yet are numbered again; a
 * refusal (`graph_line_mainline_invalid`, ...) rejects with FlowGraphApiError.
 */
export async function setFlowLineMainline(flowId: string, source: string, target: string | null): Promise<void> {
  try {
    await putRequest<Raw>(`${graphPath(flowId)}/lines/mainline`, { source, target }, canvasHeaders())
  } catch (error) {
    throw toGraphError(error, 'Failed to change the arrow that continues the line.')
  }
}

/** F116-5: what the existing branch merge answered for a line branch (`completed`, `conflict`, ...). */
export interface FlowLineMergeResult {
  /** The server's status (`merged`, `up_to_date`, `conflict`, `resolved_pending_review`, ... open key). */
  status: string
  /** The merge attempt left open by a conflict (the existing resolver takes it over), else null. */
  mergeId: number | null
}

/**
 * F116-5 (requirement 3.6): POST /api/v1/projects/{projectId}/git/branches/merge — the existing branch merge, used to
 * merge a line branch the run left unmerged into its Flow branch (the Flow's worktree). Never pushed to origin
 * (requirement 4). A conflict is no error: the attempt stays open for the existing resolver (202).
 */
export async function mergeFlowLineBranch(projectId: string, flowId: string, lineBranch: string, flowBranch: string): Promise<FlowLineMergeResult> {
  try {
    const response = await postRequest<Raw>(`/api/v1/projects/${encodeURIComponent(projectId)}/git/branches/merge`, {
      source: { kind: 'branch', branch: lineBranch },
      target: { kind: 'worktree', branch: flowBranch, group_id: flowId },
      push: false,
    }, canvasHeaders())
    const data = response.data ?? {}
    return { status: str(data.status) ?? 'merged', mergeId: num(data.merge_id) }
  } catch (error) {
    throw toGraphError(error, 'Failed to merge the line branch.')
  }
}
