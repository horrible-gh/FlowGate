import { describe, expect, it } from 'vitest'
import workPlanMessages from '@/features/designer/inspector/features/workPlan/messages'

const lookup = (messages: Record<string, unknown>, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined), messages)

// The details' keys (rev, totals, assignment, per-card rows, open_hint, edit.*) and no_cards are gone.
const SECTION_KEYS = [
  'title',
  'progress',
  'unassigned',
  'error.unreadable',
  'error.invalid',
  'error.forbidden',
  'error.not_found',
  'error.network',
  'error.other',
]

const FAILURE_KINDS = [
  'forbidden', 'not_found', 'not_a_work_plan', 'not_editable', 'ai_running', 'owned_by_v01', 'ownership_conflict',
  'run_locked', 'not_on_card', 'disposed', 'unreadable', 'wp_changed', 'attachment_unreadable', 'already_deployed', 'not_deployed',
  'draft_conflict', 'blocked', 'preview_stale', 'target_changed', 'restore_incomplete', 'network', 'other',
]

describe('work plan messages', () => {
  it.each(['ko', 'en', 'ja'] as const)('has %s wording for every key the rules and the section use', (locale) => {
    const missing = SECTION_KEYS.filter((key) => typeof lookup(workPlanMessages[locale] as Record<string, unknown>, key) !== 'string')
    expect(missing).toEqual([])
  })

  // The deploy strings exist with the reason they are inactive; nothing names a replan, a delegation or a memo.
  it.each(['ko', 'en', 'ja'] as const)('%s wording: deploy and redeploy are worded with their inactive reason; no replan, delegation or memo wording', (locale) => {
    const messages = workPlanMessages[locale] as Record<string, unknown>
    const deployKeys = [
      'deploy.label', 'deploy.deploy', 'deploy.redeploy', 'deploy.add', 'deploy.cleanup',
      'reason.no_targets', 'reason.deployed', 'reason.not_deployed',
      'reason.no_document', 'reason.read_only_revision', 'reason.run_locked', 'reason.run_unknown', 'reason.owned_by_v01',
      'reason.ownership_conflict', 'reason.not_editable', 'reason.disposed', 'reason.ai_running', 'reason.not_on_card',
      'reason.unavailable', 'reason.status_failed', 'reason.loading', 'reason.busy',
      'blocker.wp_card_has_successor', 'blocker.deploy_chain_nonlinear', 'blocker.deploy_position_blocked', 'blocker.deploy_draft_invalid',
      'blocker.deploy_already_deployed', 'blocker.deploy_not_deployed',
      'outcome.deployed', 'outcome.no_change',
      'cleanup_dialog.title', 'cleanup_dialog.counts', 'cleanup_dialog.submit', 'cleanup_dialog.cancel',
      ...FAILURE_KINDS.map((kind) => `failure.${kind}`),
    ]
    for (const key of [...deployKeys, 'slot.plan', 'slot.deploy', 'slot_empty.deploy']) {
      expect(typeof lookup(messages, key), `${locale} ${key}`).toBe('string')
    }
    expect(lookup(messages, 'deploy.unconnected'), `${locale} deploy.unconnected`).toBeUndefined()
    // Menu items, the dialog and the failures are short single lines.
    for (const key of deployKeys) expect(String(lookup(messages, key)), `${locale} ${key}`).not.toContain('\n')
    for (const key of ['author', 'author.human', 'no_cards']) expect(lookup(messages, key), `${locale} ${key}`).toBeUndefined()
    const words = JSON.stringify(messages)
    for (const word of ['재계획', '위임', '메모', 'AI 전달', 'replan', 'delegat', '再計画']) expect(words).not.toContain(word)
  })
})
