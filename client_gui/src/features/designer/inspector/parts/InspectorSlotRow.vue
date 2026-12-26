<template>
  <!-- one v7 slot line (insp-v4 `.slot`): the document tab shows every card as
       slot lines — a document slot (Instruction · Report · Requirement · Work plan · Scenario) or a result slot (Confirmation result ·
       Expand · AI Delegate). Display only: the feature decides the values and puts its buttons in the default slot.
       `focus` marks the line the user should look at (amber bar); `danger` the failed one (red bar).
       A feature may hand its own test ids for the state and the summary (`testIds`) and may render the
       summary itself through the `summary` slot. The name opens the document (`openable`: underlined on
       hover, an `open` event).
       (CH) — the 0053 state dot is gone: the line is `name · [state badge] ·
       summary · buttons`. The state is a short text badge drawn only when it says something (a decision
       waits, something runs, the document was revised, or it is settled — dim); a neutral state ('작성 중',
       '완료') draws nothing (slotStateView). A line without a document (`empty`) says why in plain muted
       words where the badge would be.
       a line may name who writes it (`author`, O2 the earlier implementation): the instruction line
       of a run card says "지시 AI 또는 사람" in muted words before its state (slotAuthorKey; other authors draw
       nothing).
       a line whose document has no body yet (`blank`, O3 the earlier implementation has_body).
       (CH) — no author words, and a blank line has no words either: a dashed frame and a
       dim name (the list draws its hollow document icon); "비어 있음" is the line's hover text.
       a line may carry a group before its buttons (the `io` slot: the document's
       [업로드][다운로드]), in its own column. When the line is narrow the name gives way first (its column
       shrinks to 72px); at a slot list of 360px or less the group goes to a second row of the line, at the right,
       and the line grows — no button is hidden.
       (B4) — the three line states are told apart in the line: no document (`empty`) — a dashed
       frame and "문서 없음"; a document without a body (`blank`) — a solid frame, a dim name and "본문 비어 있음" in the
       same muted words; an unreadable body — the small ⚠ below.
       (B2) — an unreadable body is no longer words before the state: it is a small ⚠ at the
       head of the buttons (before History · Open), no bigger than the state badge; its words are the tooltip and the
       aria-label. The line reads `name · [state badge] · ⚠ · buttons`, and only the name ellipsises: on a narrow
       list such a line (`is-state-first`) keeps its badge, ⚠ and buttons whole; its summary gives way first, then
       the name (264px: the start of the name and … stay beside ⚠ · Invoke AI · History · Open · ✎).
       the ⚠ belongs to the document's state, not to the buttons: it sits right after
       the state badge (right after the name when the line draws no badge), and the buttons column holds only the
       buttons. The line reads `name · [state badge] ⚠ · summary · buttons`; on a narrow list the badge and ⚠ stay
       whole, the summary gives way first, then the name. -->
  <div
    class="inspector-slot"
    :class="[`inspector-slot--${kind}`, { 'is-empty': empty, 'is-blank': blank && !empty, 'is-focus': focus, 'is-danger': danger, 'has-io': !!$slots.io, 'is-state-first': warns, 'has-decision': decisionLayout }]"
    :title="view.kind === 'blank' ? view.title : undefined"
    data-test="inspector-slot"
    :data-kind="kind"
    :data-empty="empty ? 'true' : 'false'"
    :data-blank="blank && !empty ? 'true' : undefined"
    :data-name="name"
    :data-doc="id ?? undefined"
  >
    <button
      v-if="openable"
      type="button"
      class="inspector-slot-name is-link"
      :title="name"
      data-test="inspector-slot-name"
      @click="emit('open')"
    >{{ name }}</button>
    <span v-else class="inspector-slot-name" :title="name" data-test="inspector-slot-name">{{ name }}</span>
    <span class="inspector-slot-value">
      <span v-if="authorKey" class="inspector-slot-author" :title="t(authorKey)" data-test="inspector-slot-author" :data-author="author">{{ t(authorKey) }}</span>
      <span
        v-if="view.kind !== 'none' && view.text"
        class="inspector-slot-state"
        :class="[`is-${view.tone}`, { 'is-quiet': view.quiet, 'is-empty-text': view.kind === 'empty' || view.kind === 'blank' }]"
        :title="view.title"
        :data-test="testIds?.state ?? 'inspector-slot-state'"
        :data-tone="view.tone"
        :data-kind="view.kind"
      >{{ view.text }}</span>
      <span v-if="warns" class="inspector-slot-unreadable" role="img" :aria-label="t('gui.document.bodyState.unreadable')" :title="t(`gui.document.bodyState.${bodyState}`)" data-test="inspector-slot-unreadable">⚠</span>
      <template v-if="!empty">
        <slot name="summary">
          <span v-if="summary" class="inspector-slot-summary" :title="summaryTitle ?? summary" :data-test="testIds?.summary ?? 'inspector-slot-summary'">{{ summary }}</span>
        </slot>
        <span
          v-if="progress !== null && progress !== undefined"
          class="inspector-slot-progress"
          role="progressbar"
          :aria-valuenow="clamped"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-label="t('gui.designer.inspector.slot.progress')"
          data-test="inspector-slot-progress"
        ><i :style="{ width: `${clamped}%` }" /></span>
      </template>
    </span>
    <span v-if="$slots.io && !decisionLayout" class="inspector-slot-io" data-test="inspector-slot-io">
      <slot name="io" />
    </span>
    <span class="inspector-slot-buttons" data-test="inspector-slot-buttons">
      <span v-if="$slots.io && decisionLayout" class="inspector-slot-io" data-test="inspector-slot-io"><slot name="io" /></span>
      <slot />
    </span>
    <!-- an optional words line under the badge (the `detail` slot), in its own grid row
         from the value column to the end, so it keeps its room on a narrow list instead of sharing the first row. -->
    <div v-if="$slots.detail && !empty" class="inspector-slot-detail" data-test="inspector-slot-detail">
      <slot name="detail" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { lineWarns, slotAuthorKey, slotStateView, type SlotStateInput } from './slotStateView'

export type InspectorSlotState = SlotStateInput

/** Test ids a feature may put on the line's state badge and summary (its own specs read them). */
export interface InspectorSlotTestIds {
  readonly state?: string
  readonly summary?: string
}

const props = withDefaults(
  defineProps<{
    /** document: a document the card holds; result: what a run or a check gives. */
    kind?: 'document' | 'result'
    name: string
    decisionLayout?: boolean
    /** The document id behind the line (data-doc); null when there is none. */
    id?: string | null
    bodyState?: string | null
    /** The name opens the document (an `open` event). */
    openable?: boolean
    /** No document behind the line: `emptyText` says why in the line. */
    empty?: boolean
    /** Why the line has no document; the common wording otherwise. */
    emptyText?: string | null
    state?: InspectorSlotState | null
    summary?: string | null
    /** The summary's tooltip when it is a shortened preview: the whole text (default: the summary itself). */
    summaryTitle?: string | null
    /** 0..100: a progress bar after the summary (a running result). */
    progress?: number | null
    focus?: boolean
    danger?: boolean
    testIds?: InspectorSlotTestIds | null
    /** the line's author as the server sends it (`instruction_ai_or_human` is named). */
    author?: string | null
    /** the line's document has no body yet ("비어 있음"). */
    blank?: boolean
  }>(),
  {
    kind: 'document',
    id: null,
    openable: false,
    empty: false,
    emptyText: null,
    state: null,
    summary: null,
    summaryTitle: null,
    progress: null,
    focus: false,
    danger: false,
    testIds: null,
    author: null,
    blank: false,
  },
)

const emit = defineEmits<{ open: [] }>()

const { t } = useI18n()

/** The state badge, the empty wording, or nothing (slotStateView). */
const view = computed(() =>
  slotStateView(
    props.state,
    props.empty,
    props.empty ? (props.emptyText ?? t('gui.designer.inspector.slot.none')) : null,
    props.blank ? t('gui.designer.inspector.slot.blank') : null,
  ),
)

const clamped = computed(() => Math.max(0, Math.min(100, Math.round(props.progress ?? 0))))

/** The author's wording key, or null (nothing drawn). */
const authorKey = computed(() => slotAuthorKey(props.author))

/**
 * The line's document body cannot be read: the small ⚠ after the state badge.
 * Such a line is also `is-state-first` — its buttons are fixed icons (the warning comes from a card's document line,
 * which has no shrinking nav), so on a narrow list the badge, ⚠ and buttons keep their width, the summary gives way
 * first and then the name.
 */
const warns = computed(() => lineWarns({ docId: props.id, bodyState: props.bodyState }))
</script>

<style scoped>
.inspector-slot {
  display: grid;
  /* The same 72..120px name track for documents and memos, independent of button count. */
  --slot-name-width: clamp(72px, 20cqi, 120px);
  /* the buttons column may shrink below its content on a narrow Inspector (264px); the line's
     nav label then ellipsises (InspectorSlotList) and the document icon / ✎ keep their place. */
  grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr) minmax(0, max-content);
  gap: 9px;
  align-items: start;
  box-sizing: border-box;
  min-height: 38px;
  min-width: 0;
  padding: 4px 9px 4px 12px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  background: var(--fg2-theme-panel, #0e2034);
}

/* A narrow slot list (264px Inspector): the name column stays at its minimum so the buttons keep the room. */
@container (max-width: 360px) {
  .inspector-slot {
    --slot-name-width: 72px;
    grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr) minmax(0, max-content);
  }

  /* a warning line keeps its badge ⚠ and [AI call] · history · Open · ✎ whole; the name
     ellipsises below 72px. Whatever follows the badge and ⚠ (the summary, its slot, the progress bar) gives way
     first: it takes no room of its own (no gap, zero width), only what is left after the name. */
  .inspector-slot.is-state-first {
    grid-template-columns: minmax(0, var(--slot-name-width)) minmax(min-content, 1fr) max-content;
  }

  .inspector-slot.is-state-first .inspector-slot-value {
    gap: 0;
  }

  .inspector-slot.is-state-first .inspector-slot-value > :deep(:not(.inspector-slot-state, .inspector-slot-unreadable)) {
    flex: 1 1 0;
    width: 0;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* The gap, drawn inside the part that follows (so a part with no room costs none). */
  .inspector-slot.is-state-first .inspector-slot-value > :deep(* + :not(.inspector-slot-unreadable)) {
    text-indent: 8px;
  }

  /* The ⚠ keeps its own room, close to the badge it qualifies. */
  .inspector-slot.is-state-first .inspector-slot-value > * + .inspector-slot-unreadable {
    margin-left: 4px;
  }

  .inspector-slot.is-state-first .inspector-slot-value > :deep(* + .inspector-slot-progress) {
    transform: translateX(8px);
  }

  .inspector-slot.is-state-first .inspector-slot-progress {
    max-width: 120px;
  }
}

/* a line with the [업로드][다운로드] group: its own column before the buttons. */
.inspector-slot.has-io {
  grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr) max-content minmax(0, max-content);
}

/* A warning still reserves its badge, mark and controls before shrinking the name. */
.inspector-slot.has-io.is-state-first:not(.has-decision) {
  grid-template-columns: minmax(0, var(--slot-name-width)) minmax(min-content, 1fr) max-content max-content;
}

.inspector-slot-io {
  display: flex;
  align-items: center;
  min-width: 0;
}

/* 360px or less: the name is at its minimum already, so the group moves to a second row (right aligned)
   and the line grows; the buttons keep their place in the first row. */
@container (max-width: 360px) {
  .inspector-slot.has-io {
    grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr) minmax(0, max-content);
    row-gap: 4px;
    height: auto;
    min-height: 38px;
    padding-top: 4px;
    padding-bottom: 4px;
  }

  .inspector-slot.has-io.is-state-first:not(.has-decision) {
    grid-template-columns: minmax(0, var(--slot-name-width)) minmax(min-content, 1fr) max-content;
  }

  .inspector-slot.has-io .inspector-slot-io {
    grid-row: 2;
    grid-column: 1 / -1;
    justify-self: end;
  }

  .inspector-slot.has-io .inspector-slot-io :deep(.document-io-divider) {
    display: none;
  }
}

.inspector-slot-name {
  height: 28px;
  min-width: 0;
  overflow: hidden;
  padding: 0;
  border: 0;
  background: none;
  color: var(--fg2-theme-text, #dbe7f2);
  font: inherit;
  font-size: 12px;
  line-height: 28px;
  font-weight: 750;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-slot-name.is-link {
  cursor: pointer;
}

.inspector-slot-name.is-link:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

.inspector-slot-name.is-link:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}

.inspector-slot-value {
  height: 28px;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}

/* (B2): the unreadable-body mark — a glyph the size of the state badge's words, in the
   warning colour; it never gives way, so the state badge before it stays the line's main state.
   it follows the badge (or the name) in the value, closer than the value's usual gap. */
.inspector-slot-unreadable {
  flex: 0 0 auto;
  color: var(--fg2-status-warning-fg);
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  line-height: 1;
  cursor: help;
}

.inspector-slot-value > * + .inspector-slot-unreadable {
  margin-left: -4px;
}

/* The state badge (0056 F1): a short word with the tone colours of InspectorStatusChip; drawn only when
   the state says something. */
.inspector-slot-state {
  box-sizing: border-box;
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  max-width: 100%;
  height: 18px;
  padding: 0 7px;
  overflow: hidden;
  border: 1px solid var(--fg2-theme-line-strong, #2c4560);
  border-radius: var(--fg2-control-radius-pill);
  background: var(--fg2-theme-panel, #14243a);
  color: var(--fg2-theme-muted, #8ea4bb);
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  font-weight: 700;
  line-height: 1;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-slot-state.is-info {
  border-color: var(--fg2-theme-info-line, #2d5f9b);
  background: var(--fg2-theme-info-bg, #10294a);
  color: var(--fg2-accent, #8cc0ff);
}

.inspector-slot-state.is-running {
  border-color: var(--fg2-theme-violet-line, #5e4b9e);
  background: var(--fg2-theme-violet-bg, #201a3c);
  color: var(--fg2-theme-violet, #c9b6ff);
}

.inspector-slot-state.is-warning {
  border-color: var(--fg2-theme-warn-line, #7b5a17);
  background: var(--fg2-theme-warn-bg, #3b2a0d);
  color: var(--fg2-theme-warn, #ffc75d);
}

.inspector-slot-state.is-danger {
  border-color: var(--fg2-theme-danger-line, #71313d);
  background: var(--fg2-theme-danger-bg, #3a1c24);
  color: var(--fg2-theme-danger, #ff9eae);
}

.inspector-slot-state.is-success {
  border-color: var(--fg2-theme-ok-line, #246c53);
  background: var(--fg2-theme-ok-bg, #0d2b22);
  color: var(--fg2-theme-ok, #72e4b8);
}

.inspector-slot-state.is-hold {
  border-color: var(--fg2-theme-line-strong, #3a5a7a);
  background: var(--fg2-theme-panel, #13293f);
  color: var(--fg2-accent, #9fc4e8);
}

/* Settled: present but not what the operator looks for. */
.inspector-slot-state.is-quiet {
  opacity: 0.7;
}

/* Why a line has no document: plain muted words, no badge frame. */
.inspector-slot-state.is-empty-text {
  height: auto;
  padding: 0;
  border: 0;
  background: none;
  color: var(--fg2-theme-muted, #7189a2);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  font-weight: 500;
}

.inspector-slot-summary {
  flex: 1 1 0;
  width: 0;
  min-width: 0;
  overflow: hidden;
  color: var(--fg2-theme-muted, #9cb1c7);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  text-overflow: ellipsis;
}

.inspector-slot-progress {
  display: inline-block;
  flex: 0 0 auto;
  width: 120px;
  height: 6px;
  overflow: hidden;
  border-radius: 9px;
  background: var(--fg2-theme-line, #1b2f48);
}

.inspector-slot-progress i {
  display: block;
  height: 100%;
  background: var(--fg2-theme-violet, linear-gradient(90deg, #8b5cf6, #c4b5fd));
}

.inspector-slot-buttons {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  min-width: 0;
}

.inspector-slot.is-empty {
  border-style: var(--fg2-theme-solid, dashed);
  background: transparent;
}

.inspector-slot.is-empty .inspector-slot-name {
  color: var(--fg2-theme-muted, #9cb1c7);
}

/* a document without a body. the dashed frame is the line without a document's;
   a blank line keeps the usual frame (the document is there) and says "본문 비어 있음" in the muted words. */
.inspector-slot.is-blank {
  border-color: var(--fg2-theme-line-strong, #33506e);
  background: transparent;
}

.inspector-slot.is-blank .inspector-slot-name {
  color: var(--fg2-theme-muted, #7f97b0);
  font-weight: 600;
}

.inspector-slot.is-focus {
  border-color: var(--fg2-theme-warn-line, #7b5a17);
  box-shadow: inset 3px 0 0 var(--fg2-theme-warn, #f59e0b);
}

.inspector-slot.is-danger {
  border-color: var(--fg2-theme-danger-line, #6e2c38);
  box-shadow: inset 3px 0 0 var(--fg2-theme-danger, #ef4444);
}

/* who writes the line — muted, before the state; it gives way first when narrow. */
.inspector-slot-author {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--fg2-muted);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Keep compact spacing through 280px: restoring wide gaps at 241px overlaps memo badges and controls.
   (B2): the 264px Inspector (a 236px list) — tighter gaps on every line, so the buttons keep
   lining up from line to line and a warning line with all its buttons still shows the start of its name. */
@container (max-width: 280px) {
  .inspector-slot {
    column-gap: 4px;
    padding: 4px 6px 4px 8px;
  }

  .inspector-slot-buttons {
    gap: 2px;
  }

  .inspector-slot-state {
    padding: 0 5px;
  }
}
/* the `detail` line — the second row, under the badge, to the end of the line. */
.inspector-slot-detail {
  grid-row: 2;
  grid-column: 2 / -1;
  min-width: 0;
  margin-top: -4px;
}
/* 0126: keep the file/info/decision groups together and in reading order at every width. */
.inspector-slot.has-decision {
  grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr) minmax(0, max-content);
  height: auto;
  min-height: 38px;
  padding-top: 4px;
  padding-bottom: 4px;
}
.inspector-slot.has-decision .inspector-slot-buttons { flex-wrap: wrap; }
.inspector-slot.has-decision .inspector-slot-io { grid-row: auto; grid-column: auto; }
.inspector-slot.has-decision .inspector-slot-io :deep(.document-io-divider) {
  display: block; width: 1px; height: 20px; flex: 0 0 1px; margin: 0 3px; background: var(--fg2-theme-line-strong, #34465b); opacity: .9;
}
@media (max-width: 520px) {
  .inspector-slot { column-gap: 4px; padding-left: 8px; }
  .inspector-slot.has-decision .inspector-slot-buttons,
  .inspector-slot.has-decision :deep(.document-io-group) { gap: 4px; }
  .inspector-slot.has-decision :deep(.ui-icon-btn--sm) { width: 26px; height: 26px; }
  .inspector-slot.has-decision .inspector-slot-io :deep(.document-io-divider) { height: 18px; margin: 0 2px; }
}
@container (max-width: 360px) {
  .inspector-slot.has-decision { grid-template-columns: var(--slot-name-width) minmax(min-content, 1fr); }
  .inspector-slot.has-decision .inspector-slot-buttons { grid-column: 1 / -1; }
}
</style>
