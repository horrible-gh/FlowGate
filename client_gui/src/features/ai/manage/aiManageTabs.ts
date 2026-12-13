// v02test.0096 F96-3: the AI management tabs. The taskbar window shows My AI / Other settings / Policy; the full screen adds its AI
// evaluation and AI group tabs between the list and Other settings (AI list · AI evaluation · AI groups · Other settings · Policy).
export type AiWindowTab = 'ai' | 'other' | 'policy'
export type AiManageTab = AiWindowTab | 'evaluation' | 'groups'

export const AI_WINDOW_TABS: readonly AiWindowTab[] = ['ai', 'other', 'policy']

/** A `?tab=` value as a tab. Links from before Policy (`question-policy`) open Policy; anything else opens the list. */
export function parseAiManageTab(value: unknown): AiManageTab {
  if (value === 'evaluation' || value === 'groups' || value === 'other' || value === 'policy') return value
  if (value === 'question-policy') return 'policy'
  return 'ai'
}

export function isAiWindowTab(value: unknown): value is AiWindowTab {
  return typeof value === 'string' && (AI_WINDOW_TABS as readonly string[]).includes(value)
}
