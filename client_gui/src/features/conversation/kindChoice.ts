// the card kind choice row under an AI answer (📄requirement · 🐞bug · Keep unchanged).
//
// The server has the AI end its answer with one marker line (F157-1 §2):
//   <!--fg-kind-choice doc="<the start card's doc_id>" suggest="R|B|none"-->
// The marker is never shown: every marker line is taken out of the text before it is drawn (a safe Markdown render would
// otherwise show the comment as text). In its place, under the latest AI answer only, the message draws one row of
// buttons — HTML made here, its buttons carrying `data-fg-action` like the file chips (attachmentLinks.ts), so the
// message handles their clicks by the same delegation. What a button does (the kind switch) and whether the row may be
// drawn at all (the Inspector badge's rule) are the container's (KindChoiceHost in types.ts); nothing is stored.
import { escapeHtml } from '../../core/markdown/markdownRenderer'
import type { KindChoiceKind } from './types'

/** What the AI suggested: the requirement / bug button is emphasised, `none` emphasises neither. */
export type KindChoiceSuggest = KindChoiceKind | 'none'

/** The marker of one answer: the start card it is about and the suggested kind. */
export interface KindChoiceMarker {
  docId: string
  suggest: KindChoiceSuggest
}

/** The row's buttons: `data-fg-action` values the message routes to the kind choice (never to a file chip). */
export const KIND_CHOICE_ACTIONS = {
  R: 'kind-choice-r',
  B: 'kind-choice-b',
  keep: 'kind-choice-keep',
} as const

export type KindChoiceAction = (typeof KIND_CHOICE_ACTIONS)[keyof typeof KIND_CHOICE_ACTIONS]

const ACTION_VALUES: readonly string[] = Object.values(KIND_CHOICE_ACTIONS)

/** The `data-fg-action` value belongs to the kind choice row. */
export function isKindChoiceAction(action: string | null | undefined): action is KindChoiceAction {
  return !!action && ACTION_VALUES.includes(action)
}

// A whole line holding one marker (any attributes), and a marker line still being written at the very end of a body
// (an answer shown while it grows): both are taken out, so no part of a marker ever shows.
const MARKER_LINE = /^[ \t]*<!--[ \t]*fg-kind-choice\b[^\n]*?-->[ \t]*(?:\r?\n|$)/gm
const PARTIAL_TAIL = /(?:^|\n)[ \t]*<!--[ \t]*fg-kind-choice\b(?:(?!-->)[^\n])*$/
const MARKER = /^[ \t]*<!--[ \t]*fg-kind-choice\b([^\n]*?)-->[ \t]*$/
const DOC_ID = /^[A-Za-z0-9._-]{1,200}$/

function attribute(attributes: string, name: string): string | null {
  return new RegExp(`(?:^|\\s)${name}\\s*=\\s*"([^"]*)"`).exec(attributes)?.[1] ?? null
}

/** The body without any marker line (the text the message draws). The same string when it holds none. */
export function stripKindChoice(body: string): string {
  if (!body.includes('fg-kind-choice')) return body
  return body.replace(MARKER_LINE, '').replace(PARTIAL_TAIL, '').trimEnd()
}

/**
 * The marker on the answer's last line (blank lines after it aside), or null: no marker there, no usable doc id. An
 * unknown `suggest` value emphasises nothing.
 */
export function parseKindChoice(body: string): KindChoiceMarker | null {
  if (!body.includes('fg-kind-choice')) return null
  const lines = body.split(/\r?\n/)
  let last = lines.length - 1
  while (last >= 0 && !lines[last].trim()) last -= 1
  if (last < 0) return null
  const match = MARKER.exec(lines[last])
  if (!match) return null
  const docId = attribute(match[1], 'doc')?.trim() ?? ''
  if (!DOC_ID.test(docId)) return null
  const suggested = attribute(match[1], 'suggest')?.trim().toUpperCase()
  return { docId, suggest: suggested === 'R' || suggested === 'B' ? suggested : 'none' }
}

export interface KindChoiceLabels {
  /** The row's accessible name. */
  group: string
  requirement: string
  bug: string
  keep: string
  /** Tooltip of the suggested button. */
  suggested: string
}

/**
 * The row's HTML (every text escaped): 📄Requirement · 🐞Bug · Keep as is. The suggested kind's button is emphasised
 * (`is-suggested`); `busy` disables all three while a switch waits for its answer.
 */
export function kindChoiceRowHtml(marker: KindChoiceMarker, labels: KindChoiceLabels, busy = false): string {
  const disabled = busy ? ' disabled' : ''
  const button = (action: KindChoiceAction, kind: KindChoiceKind | 'keep', text: string) => {
    const suggested = kind !== 'keep' && marker.suggest === kind
    const title = suggested ? ` title="${escapeHtml(labels.suggested)}"` : ''
    return (
      `<button type="button" class="tl-kind-btn${suggested ? ' is-suggested' : ''}" data-test="tl-kind-choice-${kind.toLowerCase()}"` +
      ` data-fg-action="${action}" data-suggested="${suggested ? 'true' : 'false'}"${title}${disabled}>${escapeHtml(text)}</button>`
    )
  }
  return (
    `<div class="tl-kind-choice" data-test="tl-kind-choice" role="group" aria-label="${escapeHtml(labels.group)}"` +
    ` data-doc-id="${escapeHtml(marker.docId)}" data-suggest="${marker.suggest}" aria-busy="${busy ? 'true' : 'false'}">` +
    button(KIND_CHOICE_ACTIONS.R, 'R', `📄${labels.requirement}`) +
    button(KIND_CHOICE_ACTIONS.B, 'B', `🐞${labels.bug}`) +
    button(KIND_CHOICE_ACTIONS.keep, 'keep', labels.keep) +
    `</div>`
  )
}

/**
 * The timeline key of the message whose row may be drawn: the latest AI answer when no person's message comes after it
 * (a message still being sent counts) and its body ends with a marker; null otherwise. Status lines and FlowGate's own
 * turns between them do not matter.
 */
export function kindChoiceCandidate(
  items: readonly { kind: string; key: string; turn?: { speaker: string; body: string; deletedAt?: string | null }; pending?: boolean; failed?: boolean }[],
): string | null {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    if (item.kind !== 'message' || !item.turn) continue
    if (item.turn.speaker === 'user') return null
    if (item.turn.speaker !== 'ai') continue
    if (item.pending || item.failed || item.turn.deletedAt) return null
    return parseKindChoice(item.turn.body) ? item.key : null
  }
  return null
}

/** Keys of AI answers with a marker that a person's message follows: their row is closed for good. */
export function kindChoiceSuperseded(
  items: readonly { kind: string; key: string; turn?: { speaker: string; body: string } }[],
): string[] {
  const out: string[] = []
  let userAfter = false
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    if (item.kind !== 'message' || !item.turn) continue
    if (item.turn.speaker === 'user') userAfter = true
    else if (userAfter && item.turn.speaker === 'ai' && parseKindChoice(item.turn.body)) out.push(item.key)
  }
  return out
}
