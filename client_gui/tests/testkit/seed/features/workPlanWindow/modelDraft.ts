// The draft of the standard work plan read answer and the small readers the work plan edit model specs share.
import { bodyOf, draftOf, toWorkPlanEditView, type WorkPlanDraft } from '@/features/workPlanWindow/workPlanEditModel'
import { planBody, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

/** The cards that already started in the standard plan. */
export const STARTED = new Set(['c_d1'])

/** The display name of a registered AI, or null. */
export const providerName = (id: string): string | null => ({ aip_opus: 'Opus', aip_sonnet: 'Sonnet' } as Record<string, string>)[id] ?? null

/** The draft of the standard plan. */
export function draft(): WorkPlanDraft {
  return draftOf(toWorkPlanEditView(planReadAnswer()).body)
}

/** The Steps of the standard plan as the server sent them. */
export const baseSteps = () => planBody().steps as Array<Record<string, unknown>>

export const keys = (d: WorkPlanDraft) => bodyOf(d).steps.map((step) => step.key)
export const pairs = (d: WorkPlanDraft) => bodyOf(d).steps.map((step) => `${step.key}>${step.pair_key ?? '-'}`)
