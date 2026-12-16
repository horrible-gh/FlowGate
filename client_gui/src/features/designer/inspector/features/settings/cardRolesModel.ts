import type { CardAiRoles, AiRole, AiRoleValue } from '@/features/document'
import { REVIEW_COUNT_HIDDEN } from '@shared/utils/reviewCountChoices'
const AI_ROLES = ['instruction', 'execution', 'review'] as const
/**
 * a test card's AI tab has two zones — case writing and test run — each with its work AI · review AI · review
 * count, and no instruction AI. These are the setting keys of each zone. The test run zone keeps the card's
 * existing keys; the case writing keys are stored by the server-flow work, and until the card's settings answer carries
 * them that zone shows (and changes) the same existing values — what an existing card's values are moved to both zones as.
 */
export const TEST_AI_ZONES = {
  case_write: { execution: 'case_write_role', review: 'case_review_role', review_count: 'case_review_count' },
  test_run: { execution: 'execution_role', review: 'review_role', review_count: 'review_count' },
} as const
export type TestAiZone = keyof typeof TEST_AI_ZONES
/**
 * The AI tab's role rows, in instruction · Run · review order, for the roles the server gives the card (a WP card has no Instruction AI).
 * a card that omits its instruction keeps its instruction AI row, `held` (off, its value kept).
 * a card whose instruction already has a body never calls its instruction AI (the written
 * instruction is reused at run time), so the row shows Disabled, `held` and `written`; the stored value is not
 * changed and comes back once the instruction is empty again.
 */
export function cardRoleRows(roles: CardAiRoles | null | undefined, instruction: unknown, pending: Readonly<Record<string, unknown>> = {}, instructionWritten = false) {
  return AI_ROLES.flatMap(role => {
    const item = roles?.roles[role]
    if (!item) return []
    const field = `${role}_role` as `${AiRole}_role`
    const written = role === 'instruction' && instructionWritten
    const selected: AiRoleValue | null = written ? { kind: 'not_used' } : field in pending ? pending[field] as AiRoleValue : item.selected
    // the owner chip belongs to the AI the server read — a pick sent and not answered yet shows none.
    const ownerName = selected?.kind === 'assigned' && selected.providerId === item.providerId ? item.ownerName ?? null : null
    return [{ role, field, ...item, held: (role === 'instruction' && instruction === 'omit') || written, written, selected, ownerName }]
  })
}

/** whether the card's instruction line has a written body (the Canvas line's `has_body`). */
export function instructionWritten(lines: readonly { readonly slot: string; readonly docId: string | null; readonly hasBody?: boolean }[] | null | undefined): boolean {
  return !!lines?.some(line => line.slot === 'instruction' && line.docId !== null && line.hasBody === true)
}
export const SETTINGS_FIELDS = { run: ['instruction'], test: ['instruction', 'result_cause', 'follow_scope'], plan: ['pre_instruction_auto'] } as const
export const AI_FIELDS = { run: ['review_count', 'review_basis', 'after_review_exhausted', 'instruction_review_ai', 'instruction_review_count', 'time_limit_sec', 'restart', 'verify_max_runs', 'verify_run_sec'], test: ['review_count', 'auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs'], plan: ['review_count', 'review_basis', 'after_review_exhausted', 'time_limit_sec', 'restart'] } as const
/** the AI tab's [Advanced ▾] — Run settings (Restart · execution time limit · review criteria), then instruction review. */
export const AI_ADVANCED_FIELDS = { run: ['restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'review_basis', 'after_review_exhausted'], instructionReview: ['instruction_review_ai', 'instruction_review_count'] } as const
/**
 * (CH Coff): the AI tab's ⚙ of each AI row opens that AI's own advanced settings —
 * Instruction AI: instruction review AI · instruction review count; Run AI: restart · execution time limit · maximum verification count · time per verification
 * (the two verification options are for work cards only); Review AI: review criteria · when the review limit is exhausted.
 */
export const AI_GEAR_FIELDS = { instruction: ['instruction_review_ai', 'instruction_review_count'], execution: ['restart', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec'], review: ['review_basis', 'after_review_exhausted'] } as const
/**
 * a test card has one ⚙ — beside the test run zone's work AI (the case writing zone has
 * none) — holding its time settings: Code run time (one `check: code` case without its own `timeout_sec`), AI verdict
 * [Case count | Fixed] · Manual check time (one `check: manual` judgement), and Count only while the judgement is
 * fixed. They live in the window only, so the AI tab keeps its rows. A code case's own time limit (case window) wins over
 * the card's code run time.
 */
export const TEST_GEAR_FIELDS = ['auto_case_timeout_sec', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs'] as const
/**
 * The old review count choices were None, 1, 2, or 3. The AI
 * tab's review counts are the server's (0 · 1 … the effective maximum, ai_repeat_count_max), so a maximum of 5 offers
 * 4 times and 5 times; only "until it passes" (-1) stays off the tab, as in the mockup.
 */
export const AI_REVIEW_COUNT_HIDDEN: readonly number[] = REVIEW_COUNT_HIDDEN
