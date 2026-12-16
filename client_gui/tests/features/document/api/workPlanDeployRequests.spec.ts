import { beforeEach, describe, expect, it } from 'vitest'
import {
  workPlanDeployExecute,
  workPlanDeployFailureOf,
  workPlanDeployPreview,
  workPlanDeployStatus,
  type WorkPlanDeployPreview,
} from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import {
  DEPLOY_DOC,
  DEPLOY_FLOW,
  DEPLOY_PATH,
  DEPLOY_PREVIEW_PATH,
  deployCardRow,
  deployExecuteBody,
  deployServer,
  deployStatusBody,
  type DeployServer,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployServer'
import { settle } from '@testkit/time/settle'

const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data } })
const networkFailure = () => ({ isAxiosError: true, message: 'Network Error', request: {} })

let server: DeployServer

beforeEach(() => {
  server = deployServer()
})

describe('the deploy requests of a work plan', () => {
  it('reads the deploy status of the document and gives its counts, cards and modes in camelCase', async () => {
    server.status = deployStatusBody({
      deployed_count: 2,
      target_count: 1,
      missing_count: 0,
      orphan_count: 1,
      mismatch_count: 1,
      cards: [{ card_id: 'c_t1', node_key: 'gn_a', doc_type: 'T', valid: true, in_plan: true }, { card_id: 'c_old', node_key: 'gn_b', doc_type: 'N', valid: false, in_plan: false }],
      modes: { first: false, add: true, cleanup: true },
    })
    const read = await workPlanDeployStatus(DEPLOY_DOC)
    await settle()
    expect(apiFake.sequence()).toEqual([`GET ${DEPLOY_PATH}`])
    expect(read).toEqual({
      docId: DEPLOY_DOC,
      flowId: DEPLOY_FLOW,
      wpNodeKey: 'gn_wp',
      ownership: 'graph',
      wpRevisionNo: 4,
      deployable: true,
      reason: null,
      deployedCount: 2,
      targetCount: 1,
      missingCount: 0,
      orphanCount: 1,
      mismatchCount: 1,
      cards: [{ cardId: 'c_t1', nodeKey: 'gn_a', docType: 'T', valid: true, inPlan: true }, { cardId: 'c_old', nodeKey: 'gn_b', docType: 'N', valid: false, inPlan: false }],
      modes: { first: false, add: true, cleanup: true },
    })
    server.status = deployStatusBody({ deployable: false, reason: 'flow_owned_by_v01', ownership: 'v01', modes: { first: false, add: false, cleanup: false } })
    expect(await workPlanDeployStatus(DEPLOY_DOC)).toMatchObject({ deployable: false, reason: 'flow_owned_by_v01', ownership: 'v01' })
  })

  it('previews a mode at a plan revision and normalizes the cards, the blockers and the baseline', async () => {
    server.previewReply = () =>
      apiFake.ok(
        server.preview('cleanup', {
          cards: [
            deployCardRow('c_t1', 'already_deployed', { instruction: 'instruction_kept', instruction_reason: 'has_body', settings_skipped: [{ field: 'ai', reason: 'unknown_ai' }] }),
            deployCardRow('c_old', 'remove'),
            deployCardRow('c_keep', 'kept_orphan', { reason: 'has_history' }),
          ],
          blockers: [{ code: 'deploy_chain_nonlinear', node_keys: ['gn_x'], edge_ids: ['e1'] }, { code: 'deploy_draft_invalid', errors: [{ field: 'nodes', reason: 'too_many_items' }] }],
          executable: false,
          baseline: { wp_revision_no: 4, plan_digest: 'abc', draft_version: 7, base_revision_no: 3, remove_node_keys: ['gn_old'] },
        }),
      )
    const preview = await workPlanDeployPreview(DEPLOY_DOC, 'cleanup', 4)
    await settle()
    expect(apiFake.sequence()).toEqual([`POST ${DEPLOY_PREVIEW_PATH}`])
    expect(server.previews()).toEqual([{ mode: 'cleanup', wp_revision_no: 4 }])
    expect(preview.mode).toBe('cleanup')
    expect(preview.cards[0]).toEqual({
      cardId: 'c_t1',
      docType: 'T',
      nodeKey: 'gn_c_t1',
      result: 'already_deployed',
      reason: null,
      instruction: 'instruction_kept',
      instructionReason: 'has_body',
      settingsSkipped: [{ field: 'ai', reason: 'unknown_ai' }],
    })
    expect(preview.cards.map((card) => card.result)).toEqual(['already_deployed', 'remove', 'kept_orphan'])
    expect(preview.blockers.map((blocker) => [blocker.code, blocker.nodeKeys, blocker.edgeIds, blocker.errors])).toEqual([
      ['deploy_chain_nonlinear', ['gn_x'], ['e1'], []],
      ['deploy_draft_invalid', [], [], [{ field: 'nodes', reason: 'too_many_items' }]],
    ])
    expect([preview.writes, preview.noChange, preview.executable]).toEqual([true, false, false])
    expect(preview.counts).toEqual({ deployedCount: 0, targetCount: 2, missingCount: 2, orphanCount: 0, mismatchCount: 0 })
    expect(preview.baseline).toEqual({ wpRevisionNo: 4, planDigest: 'abc', draftVersion: 7, baseRevisionNo: 3, removeNodeKeys: ['gn_old'] })
  })

  it('executes with the mode and the baseline of its preview exactly as the server sent them and normalizes the answer', async () => {
    const sent = { wp_revision_no: 4, plan_digest: 'digest-1', draft_version: 0, base_revision_no: 3, remove_node_keys: ['gn_old', 'gn_older'] }
    server.previewReply = () => apiFake.ok(server.preview('cleanup', { baseline: sent }))
    server.executeReply = () => apiFake.ok(deployExecuteBody('cleanup', { removed_node_keys: ['gn_old', 'gn_older'], created_node_keys: [], key_map: {} }))
    const preview = await workPlanDeployPreview(DEPLOY_DOC, 'cleanup', 4)
    const result = await workPlanDeployExecute(DEPLOY_DOC, preview)
    await settle()
    expect(server.executions()).toEqual([{ mode: 'cleanup', ...sent }])
    expect(result).toMatchObject({ mode: 'cleanup', noChange: false, draftVersion: 12, createdNodeKeys: [], removedNodeKeys: ['gn_old', 'gn_older'], keyMap: {} })
    // A first deployment: the key map and the cards with their node keys.
    server.previewReply = (body) => apiFake.ok(server.preview(String(body.mode)))
    server.executeReply = (body) => apiFake.ok(deployExecuteBody(String(body.mode)))
    const first = await workPlanDeployExecute(DEPLOY_DOC, await workPlanDeployPreview(DEPLOY_DOC, 'first', 4))
    await settle()
    expect(server.executions()[1]).toEqual({ mode: 'first', wp_revision_no: 4, plan_digest: 'sha-2', draft_version: 12, base_revision_no: 3, remove_node_keys: [] })
    expect(first.keyMap).toEqual({ c_t1: 'gn_a', c_t2: 'gn_b' })
    expect(first.cards.map((card) => card.nodeKey)).toEqual(['gn_a', 'gn_b'])
    expect(first.counts.deployedCount).toBe(2)
  })

  it('refuses a copied, edited or hand-made baseline before anything is sent', async () => {
    const preview = await workPlanDeployPreview(DEPLOY_DOC, 'first', 4)
    expect(Object.isFrozen(preview.baseline)).toBe(true)
    expect(() => {
      ;(preview.baseline as { draftVersion: number | null }).draftVersion = 99
    }).toThrow()
    const forged: WorkPlanDeployPreview = { ...preview, baseline: { ...preview.baseline, draftVersion: 99 } }
    await expect(workPlanDeployExecute(DEPLOY_DOC, forged)).rejects.toThrow(/baseline of its preview/)
    await expect(
      workPlanDeployExecute(DEPLOY_DOC, { mode: 'first', baseline: { wpRevisionNo: 4, planDigest: 'x', draftVersion: 1, baseRevisionNo: 0, removeNodeKeys: [] } }),
    ).rejects.toThrow()
    await settle()
    expect(server.executions()).toEqual([])
    await workPlanDeployExecute(DEPLOY_DOC, preview)
    await settle()
    expect(server.executions()).toEqual([{ mode: 'first', wp_revision_no: 4, plan_digest: 'sha-1', draft_version: 11, base_revision_no: 3, remove_node_keys: [] }])
  })

  it.each([
    [403, { ok: false, code: 'forbidden', message: 'm' }, 'forbidden', false],
    [404, { ok: false, code: 'wp_not_found', message: 'm' }, 'not_found', false],
    [422, { ok: false, code: 'not_a_work_plan', message: 'm' }, 'not_a_work_plan', false],
    [422, { ok: false, code: 'wp_not_editable', message: 'm', reason: 'final_approved' }, 'not_editable', false],
    [422, { ok: false, code: 'invalid_request', message: 'm', errors: [] }, 'invalid', false],
    [423, { ok: false, code: 'GROUP_AI_RUN_LOCKED', message: 'm' }, 'ai_running', false],
    [423, { detail: { code: 'GROUP_AI_RUN_LOCKED' } }, 'ai_running', false],
    [409, { ok: false, code: 'flow_owned_by_v01', message: 'm' }, 'owned_by_v01', false],
    [409, { ok: false, code: 'flow_ownership_conflict', message: 'm' }, 'ownership_conflict', false],
    [409, { ok: false, code: 'graph_run_locked', message: 'm' }, 'run_locked', false],
    [409, { ok: false, code: 'wp_not_on_card', message: 'm' }, 'not_on_card', false],
    [409, { ok: false, code: 'flow_disposed', message: 'm' }, 'disposed', false],
    [409, { ok: false, code: 'wp_unreadable', message: 'm' }, 'unreadable', false],
    [409, { ok: false, code: 'wp_changed', message: 'm', reason: 'plan_digest' }, 'wp_changed', true],
    [409, { ok: false, code: 'wp_attachment_unreadable', message: 'm', card_id: 'c_t1', reason: 'digest_mismatch' }, 'attachment_unreadable', false],
    [409, { ok: false, code: 'deploy_already_deployed', message: 'm' }, 'already_deployed', false],
    [409, { ok: false, code: 'deploy_not_deployed', message: 'm' }, 'not_deployed', false],
    [409, { ok: false, code: 'draft_version_conflict', message: 'm' }, 'draft_conflict', true],
    [409, { ok: false, code: 'deploy_blocked', message: 'm', blockers: [{ code: 'deploy_draft_invalid', errors: [{ field: 'nodes', reason: 'too_many_items' }] }] }, 'blocked', false],
    [409, { ok: false, code: 'deploy_preview_stale', message: 'm', node_keys: ['gn_x'] }, 'preview_stale', true],
    [409, { ok: false, code: 'instruction_target_changed', message: 'm' }, 'target_changed', false],
    [500, { ok: false, code: 'deploy_restore_incomplete', message: 'm', doc_ids: ['d1', 'd2'] }, 'restore_incomplete', false],
    [500, { ok: false, code: 'internal_error', message: 'm' }, 'other', false],
    [409, { ok: false, code: 'something_new', message: 'm' }, 'other', false],
  ] as const)('reads a %s answer %j as the %s failure (stale: %s)', (statusCode, data, kind, stale) => {
    const failure = workPlanDeployFailureOf(axiosError(statusCode, data))
    expect(failure.kind).toBe(kind)
    expect(failure.stale).toBe(stale)
    expect(failure.status).toBe(statusCode)
    if ('message' in data) expect(failure.message).toBe('m')
    if (kind === 'blocked') expect(failure.blockers.map((blocker) => [blocker.code, blocker.errors])).toEqual([['deploy_draft_invalid', [{ field: 'nodes', reason: 'too_many_items' }]]])
    if (kind === 'restore_incomplete') expect(failure.docIds).toEqual(['d1', 'd2'])
    if (kind === 'not_editable') expect(failure.reason).toBe('final_approved')
    if (kind === 'wp_changed') expect(failure.reason).toBe('plan_digest')
    if (kind === 'attachment_unreadable') expect(failure.cardId).toBe('c_t1')
  })

  it('reads a request that got no answer as a network failure', () => {
    expect(workPlanDeployFailureOf(networkFailure()).kind).toBe('network')
  })
})
