// The edge level on the timeline: the one line of work the strong level blocked under an answer (TimelineMessage draws it
// with [Allow this time]) and whether the latest AI answer was given at the base level because the setting could not be read.
import type { EdgeAllow, EdgeStep } from './types'

type Translate = (key: string, named?: Record<string, unknown>) => string

const STEP_KEYS: Record<EdgeStep, string> = {
  requirement: 'gui.conversation.message.edge.step_requirement',
  investigation: 'gui.conversation.message.edge.step_investigation',
  design: 'gui.conversation.message.edge.step_design',
}

/** The work to allow as plain text: the AI's own words, else what the server refused and the steps missing for it. */
export function edgeAllowText(allow: Pick<EdgeAllow, 'text' | 'action' | 'missingSteps'>, t: Translate): string {
  if (allow.text) return allow.text
  const card = allow.action === 'card_run'
  if (!allow.missingSteps.length) return t(card ? 'gui.conversation.message.edge.card_run' : 'gui.conversation.message.edge.source_change')
  const steps = allow.missingSteps.map((step) => t(STEP_KEYS[step])).join(', ')
  return t(card ? 'gui.conversation.message.edge.card_run_without' : 'gui.conversation.message.edge.source_change_without', { steps })
}

/** The latest AI answer on screen (turns in seq order) was given at the base level because the setting could not be read. */
export function latestAnswerFellBack(
  turns: readonly { speaker: string; deletedAt?: string | null; edgeContext?: { fallback: boolean } | null }[],
): boolean {
  for (let i = turns.length - 1; i >= 0; i--) {
    if (turns[i].speaker === 'ai' && !turns[i].deletedAt) return turns[i].edgeContext?.fallback === true
  }
  return false
}
