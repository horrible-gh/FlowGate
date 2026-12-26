import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { flowNodeStateDisplay } from '../../palette/flowNodeKinds'
import { cardStateReasonText, cardStateTitle, inspectorCardState, isJoinTarget, type InspectorTarget } from './inspectorTarget'

export type PillTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

/** Tones of the server states when they lead the pill (no Canvas state). */
const REVIEW_TONES: Readonly<Record<string, PillTone>> = {
  pending_review: 'warning',
  approved: 'success',
  rejected: 'danger',
  revised: 'info',
  wf_in_progress: 'info',
  wf_done: 'success',
}
const RUN_TONES: Readonly<Record<string, PillTone>> = {
  pending: 'neutral',
  open: 'info',
  running: 'info',
  review: 'warning',
  done: 'success',
  completed: 'success',
  rejected: 'danger',
  failed: 'danger',
  stopped: 'neutral',
}

/* The Canvas state each server value stands for (server canvas_mapping.py `_STATE_BY_REVIEW` /
   `_STATE_BY_NODE_RUN`): a server state that maps to the shown Canvas state says the same thing
   and is not shown again; any other (or unknown) value becomes the `· sub`. */
const STATE_BY_REVIEW: Readonly<Record<string, string>> = {
  approved: 'done',
  wf_done: 'done',
  pending_review: 'review',
  revised: 'review',
  rejected: 'blocked',
  wf_in_progress: 'in_progress',
}
const STATE_BY_RUN: Readonly<Record<string, string>> = {
  pending: 'draft',
  open: 'in_progress',
  review: 'review',
  done: 'done',
  rejected: 'blocked',
}

/** The merge states a join card's pill names instead of its card state (the Canvas card's integration marks). */
const JOIN_MERGE_TONES: Readonly<Record<string, PillTone>> = {
  pending: 'info',
  integrating: 'info',
  conflict: 'danger',
  failed: 'danger',
}

/** The rejected values a Canvas `blocked` comes from (canvas_mapping.py `_STATE_BY_REVIEW` / `_STATE_BY_NODE_RUN`). */
const REJECTED = 'rejected'

/** The tooltip part of a server value: "display (raw)", or the raw value alone. */
const tipOf = (display: string | null, raw: string): string => (raw ? (display ? `${display} (${raw})` : raw) : '—')

export interface HeaderPill {
  readonly label: string
  readonly tone: PillTone
  readonly sub: string | null
  readonly title: string
}

// The v7 single status pill of the Inspector header (see the head of InspectorHeader.vue).
export function useInspectorHeaderPill(getTarget: () => InspectorTarget) {
  const { t, te } = useI18n()

  const state = computed(() => flowNodeStateDisplay(getTarget().canvasState))
  /** A join card's merge under way or stopped: merging is its whole work, so it is its state. */
  const joinMerge = computed(() => {
    const status = getTarget().nodeRun?.integrationStatus ?? ''
    return isJoinTarget(getTarget()) && status in JOIN_MERGE_TONES ? status : null
  })
  // a Graph card with a run says what its Canvas card says (Working · Awaiting authoring · No result …).
  const cardState = computed(() => (joinMerge.value ? null : inspectorCardState(getTarget())))

  /** Display name of a server value, or null when it has none (an internal code never shows as text). */
  function displayOf(group: 'review_status' | 'run_status', value: string): string | null {
    const key = `gui.designer.inspector.${group}.${value}`
    return te(key) ? t(key) : null
  }

  const reviewStatusText = computed(() => {
    const value = getTarget().docReviewStatus ?? ''
    return value ? displayOf('review_status', value) : null
  })
  const runStatusText = computed(() => {
    const value = getTarget().nodeRun?.status ?? ''
    return value ? displayOf('run_status', value) : null
  })
  const stateText = computed(() => (state.value ? t(`gui.designer.center.node_states.${state.value.key}`) : ''))

  const pill = computed<HeaderPill | null>(() => {
    const canvas = state.value
    const doc = getTarget().docReviewStatus ?? ''
    const run = getTarget().nodeRun?.status ?? ''
    if (!canvas && !doc && !run) return null
    const docText = reviewStatusText.value
    const runText = runStatusText.value
    let label: string
    let tone: PillTone
    const card = cardState.value
    const merge = joinMerge.value
    if (merge) {
      label = t(`gui.designer.center.integration.${merge}`)
      tone = JOIN_MERGE_TONES[merge]
    } else if (card) {
      // The card state leads (center/graph/cardStateView.ts — the run's own facts, never the Canvas `in_progress`).
      label = card.labelParams ? t(card.labelKey, card.labelParams) : t(card.labelKey)
      tone = card.tone
    } else if (canvas?.key === 'blocked' && doc === REJECTED && docText) {
      // A rejected document: Rejected, not the Canvas word for it.
      label = docText
      tone = REVIEW_TONES[doc] ?? canvas.tone
    } else if (canvas?.key === 'blocked' && run === REJECTED && runText) {
      // A rejected Graph node run, the same.
      label = runText
      tone = RUN_TONES[run] ?? canvas.tone
    } else if (canvas) {
      label = stateText.value
      tone = canvas.tone
    } else if (doc && (docText || !runText)) {
      // A document value without a display name leads only when nothing better is there.
      label = docText ?? doc
      tone = REVIEW_TONES[doc] ?? 'neutral'
    } else {
      label = runText ?? run
      tone = RUN_TONES[run] ?? 'neutral'
    }
    // The sub: a server state with a display name that says something else than the label.
    const subs: (string | null)[] = []
    if (card) {
      // (B-5): the card state alone — a document's review state is no second state beside it
      // (pending_review / revised / approved stay in the tooltip, the documents tab and data-doc-status); Rejected stays.
      if (doc === REJECTED) subs.push(docText)
    } else if (canvas && !merge) {
      if (doc && STATE_BY_REVIEW[doc] !== canvas.key) subs.push(docText)
      if (run && STATE_BY_RUN[run] !== canvas.key) subs.push(runText)
    } else if (doc && run && label === docText && STATE_BY_RUN[run] !== STATE_BY_REVIEW[doc]) {
      subs.push(runText)
    }
    const sub = subs
      .filter((text): text is string => text !== null && text !== label)
      .filter((text, index, all) => all.indexOf(text) === index)
      .join(' · ')
    const tip = t('gui.designer.inspector.header.state_tip', { doc: tipOf(docText, doc), run: tipOf(runText, run) })
    // (B-5): why the result waits, in the tooltip only.
    // a failed AI call's short cause worded as the Canvas card words it (cardStateReasonText);
    // any other reason as sent.
    const reason = cardStateReasonText(card, t)
    const title = reason ? `${tip}\n${cardStateTitle(label, card, t)}` : tip
    return { label, tone, sub: sub || null, title }
  })

  return { state, cardState, reviewStatusText, runStatusText, stateText, pill }
}
