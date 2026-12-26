<template>
  <!-- Inspector header row (v7, fixed 40px): kind icon box, kind
       badge and the Node title on the left; the meta part, the state chip and the actions on the
       right.
       a design Node shows the same glyph and name as its Canvas card
       (Basic design / Protocol / Logic / DBDesign).
       (rule 7): the target's real states next to the Canvas state
       chip — the bound document's review status and, on a Graph Node, its run status — each as
       the display text of the server value (an unknown value shows as sent). The meta / actions
       slots take the parts the Frame lays out from the registry.
       the rest of the v7 header line, on every card (insp.js render):
       the Read-only tag from the target, the ✎ Note button (no memo API yet: shown disabled, 0051-R
       §2.3), the ● dot on the state pill, and the ⋯ menu at the end with its one common item,
       ID Copy (the document id, v7 took it out of the header line). Card-specific menu items come
       through the `menu` slot.
       stage 2 — the `kind` slot: a card feature may replace the static kind badge
       (the R/B Type badge ▾ of kindSwitch); the three state texts (document review status · run
       status · ● Canvas state) sit in one pill group, the v7 single status pill; and the line never
       spills: it clips at its own edge, the actions scroll sideways when the Inspector is at its
       264px minimum, and the ✎ Note label folds to its glyph below 420px.
       the ✎ Memo is the `memo` slot: a feature part (features/memo) writes and opens
       the card's memo; with none (a Node without a document) the dim, disabled ✎ Note stays.
       the v7 single status pill (0035 insp.js render `● {st} · {sub}`,
       stTip): one user-facing label — the Canvas state, else the document review status, else the
       run status — and a `· sub` only for a server state that says something else than the label
       (the server's own Canvas mapping decides "the same"). Internal values (wf_*, run status) never
       show as text: a value without a display name is left to the tooltip (unless it is all there
       is); the raw values sit in the tooltip, in data attributes and in hidden spans.
       a Canvas `blocked` is the server's translation of a rejection
       (canvas_mapping.py: rejected → blocked). The pill names what happened — the rejection's own
       display name (Rejected, v7 work.rej `st:['Rejected','danger']`) — instead of the Canvas word (On hold);
       the Canvas value stays in data-state, the hidden state span and the Canvas card.
       at the 264px Inspector the line keeps its ⋯ and its pill label: the title
       gives way first, then the meta part (Author) and the actions shrink and clip instead of pushing
       the ⋯ menu out of the line.
       (R: title, state and the real actions stay visible on a narrow
       Inspector) — one line cannot hold them below about 560px (measured: the title went to 0 and the
       pill / actions were cut up to a 504px Inspector), so there the header becomes two lines: the
       title line (icon, kind, title, meta, ✎, ⋯) and the state line (Read-only, ● pill, actions), the
       actions wrapping instead of scrolling. The frame around the header is the size container the
       header itself is laid out by. Wider Inspectors keep the v7 single 40px line unchanged.
       (B1, moved here from the Canvas card): the card's own title is edited in its title area. A
       title that may be edited now (`target.canEditTitle`, with the host's `saveTitle`) turns into an input in place on a
       click, or on Enter / F2 when focused; a title that only repeats the kind name (so not shown) keeps a small ✎ entry.
       Enter saves, Esc or a press outside cancels; Enter / Esc while an IME composes only end the composition. Right of
       the input, the length (30, as the server counts) or why the title was refused — the input stays; the input and that
       note are one item of the line (the title area), so at any Inspector width they share the title's room (where the note
       clips, the input's tooltip names the refusal). A card that starts
       running meanwhile, or a save refused as running (`node_title_locked`), closes the edit with the lock note. The save
       goes to the Flow and card the edit was opened on; another card selected meanwhile closes the edit, and a late answer
       only reaches its own card (the session's Graph). Nothing is shown before the server answered: the title shown is the
       target's (the session's, its version order). -->
  <div class="inspector-header-frame">
    <header
      class="inspector-header"
      :style="{ '--inspector-kind-accent': kind.accent }"
      data-test="designer-inspector-header"
      :data-kind="kind.key"
      :data-read-only="target.readOnly ?? ''"
    >
      <span class="inspector-header-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <path :d="kind.icon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <slot name="kind">
        <span class="inspector-header-kind" data-test="designer-inspector-kind">{{ t(kindLabelKey) }}</span>
      </slot>
      <!-- the card's short id (`F74-1`) after the kind chip, before the title. A press copies the full
           id (`flowgate.v02test.F74-1`) and says Copied for a moment; none while the card has no number. -->
      <button
        v-if="target.cardRef"
        type="button"
        class="inspector-header-card-id"
        :class="{ 'is-copied': copiedWhat === 'card' }"
        :disabled="!clipboard"
        :title="t('gui.designer.inspector.header.card_id_copy', { id: target.cardRef.full })"
        :aria-label="t('gui.designer.inspector.header.card_id_copy', { id: target.cardRef.full })"
        data-test="designer-inspector-card-id"
        :data-full-id="target.cardRef.full"
        @click="copyText(target.cardRef?.full, 'card')"
      >{{ target.cardRef.short }}<span class="inspector-header-card-id-glyph" aria-hidden="true">{{ copiedWhat === 'card' ? '✓' : '⧉' }}</span></button>
      <span
        v-if="target.cardRef && copiedWhat === 'card'"
        class="inspector-header-card-id-copied"
        role="status"
        data-test="designer-inspector-card-id-copied"
      >{{ t('gui.designer.inspector.header.card_id_copied') }}</span>
      <!-- The title area: one header item holding the title (or its input) and the note right of it, so they share
           the title's room and shrink together instead of pushing the ✎ Note and ⋯ off the line. -->
      <span
        class="inspector-header-title-area"
        :class="{ 'is-editing': editing }"
        data-test="designer-inspector-title-area"
      >
        <span v-if="editing" ref="editorEl" class="inspector-header-title-editor" data-test="designer-inspector-title-editor">
          <input
            ref="inputEl"
            v-model="draft"
            type="text"
            class="inspector-header-title-input"
            :aria-label="t('gui.designer.nodeTitle.input')"
            :title="error ?? t('gui.designer.nodeTitle.hint')"
            :aria-invalid="error ? 'true' : undefined"
            :disabled="saving"
            data-test="designer-inspector-title-input"
            @input="error = null"
            @keydown="onInputKeydown"
            @compositionstart="composing = true"
            @compositionend="composing = false"
          />
        </span>
        <span
          v-else-if="!titleRepeatsKind"
          class="inspector-header-title"
          :class="{ 'is-editable': titleEditable }"
          :title="target.title"
          :role="titleEditable ? 'button' : undefined"
          :tabindex="titleEditable ? 0 : undefined"
          data-test="designer-inspector-title"
          @click="openEdit"
          @keydown="onTitleKeydown"
        >{{ target.title }}</span>
        <button
          v-else
          type="button"
          class="inspector-header-title-edit"
          :disabled="!titleEditable"
          :aria-label="titleEditTooltip"
          :title="titleEditTooltip"
          data-test="designer-inspector-title-edit"
          @click="openEdit"
        >✎</button>
        <span
          v-if="note"
          class="inspector-header-title-note"
          :class="`is-${note.tone}`"
          :role="note.tone === 'hint' ? undefined : note.tone === 'error' ? 'alert' : 'status'"
          :title="note.text"
          data-test="designer-inspector-title-note"
          :data-tone="note.tone"
        >{{ note.text }}</span>
      </span>
      <span class="inspector-header-gap" />
      <span v-if="$slots.meta" class="inspector-header-meta" data-test="designer-inspector-meta"><slot name="meta" /></span>
      <slot v-if="!isJoin" name="memo">
        <button
          type="button"
          class="inspector-header-memo"
          disabled
          :title="t('gui.designer.inspector.header.memo_unavailable')"
          data-test="designer-inspector-memo"
        >✎ <span class="inspector-header-memo-label">{{ t('gui.designer.inspector.header.memo') }}</span></button>
      </slot>
      <slot name="state">
      <span
        v-if="pill"
        ref="pillEl"
        class="inspector-header-pill"
        :class="[`inspector-header-pill--${pill.tone}`, { 'is-intervention': cardState?.key === 'needs_intervention' || cardState?.key === 'system_error' }]"
        :title="aiTip ? undefined : pill.title"
        :aria-label="aiTip && aiTipReason ? aiTipLine : [pill.label, pill.title].filter(Boolean).join(' · ')"
        :tabindex="aiTip ? 0 : undefined"
        :aria-describedby="aiTip && aiTipOpen ? 'inspector-ai-unavailable-tip' : undefined"
        @mouseenter="aiTipOpen = aiTip" @mouseleave="aiTipOpen = false" @focus="aiTipOpen = aiTip" @blur="aiTipOpen = false"
        data-test="designer-inspector-pill"
        :data-tone="pill.tone"
        :data-state="target.canvasState ?? ''"
        :data-card-state="cardState?.key ?? ''"
        :data-doc-status="target.docReviewStatus ?? ''"
        :data-run-status="target.nodeRun?.status ?? ''"
      >
        <span v-if="cardState?.key === 'needs_intervention' || cardState?.key === 'system_error'" class="inspector-header-state-icon" role="img" :aria-label="pill.label" :title="pill.title" data-test="designer-inspector-intervention">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="cardState.key === 'system_error' ? 'M4 4l16 16 M20 4L4 20 M12 2a10 10 0 1 0 0 20a10 10 0 0 0 0-20' : 'M12 3L2 21h20L12 3z M12 9v5 M12 17h.01'" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </span>
        <span v-else class="inspector-header-pill-label" data-test="designer-inspector-pill-label">{{ pill.label }}</span>
        <span v-if="pill.sub" class="inspector-header-pill-sub" data-test="designer-inspector-pill-sub">· {{ pill.sub }}</span>
        <!-- The server values stay in the DOM (hidden: the raw value as data-value, the display name as
             text) for tests and debugging. -->
        <span
          v-if="target.docReviewStatus"
          hidden
          data-test="designer-inspector-doc-status"
          :data-value="target.docReviewStatus"
        >{{ reviewStatusText ?? '' }}</span>
        <span
          v-if="target.nodeRun?.status"
          hidden
          data-test="designer-inspector-run-status"
          :data-value="target.nodeRun.status"
        >{{ runStatusText ?? '' }}</span>
        <span v-if="state" hidden data-test="designer-inspector-state" :data-value="state.key">{{ stateText }}</span>
      </span>
      <AiUnavailableTip v-if="pill && aiTip" id="inspector-ai-unavailable-tip" :open="aiTipOpen" :anchor="pillEl" :label="aiTipLabel" :reason="aiTipReason" />
      </slot>
      <div v-if="$slots.actions" class="inspector-header-actions" data-test="designer-inspector-actions">
        <slot name="actions" />
      </div>
      <Dropdown>
        <template #trigger="{ toggle, triggerAttrs }">
          <IconButton
            v-bind="triggerAttrs"
            class="inspector-header-more"
            :label="t('gui.designer.inspector.header.more')"
            :title="t('gui.designer.inspector.header.more')"
            variant="secondary"
            size="sm"
            data-test="designer-inspector-more"
            @click="toggle"
          >⋯</IconButton>
        </template>
        <template #default="{ close }">
          <button
            type="button"
            role="menuitem"
            class="inspector-header-menu-item"
            :disabled="!canCopy"
            data-test="designer-inspector-copy-id"
            :data-copy-id="copyTarget ?? ''"
            @click="copyId"
          >{{ t(copiedWhat === 'menu' ? 'gui.designer.inspector.header.copied' : 'gui.designer.inspector.header.copy_id') }}</button>
          <!-- with a card number Copy ID copies the card id; the bound document's own id stays
               copyable here. -->
          <button
            v-if="target.cardRef && target.docId"
            type="button"
            role="menuitem"
            class="inspector-header-menu-item"
            :disabled="!clipboard"
            :title="target.docId"
            data-test="designer-inspector-copy-doc-id"
            @click="copyText(target.docId, 'doc')"
          >{{ t(copiedWhat === 'doc' ? 'gui.designer.inspector.header.doc_id_copied' : 'gui.designer.inspector.header.copy_doc_id') }}</button>
          <slot name="menu" :close="close" />
          <!-- Discard… / Undo discard — the Canvas card menu's own items (a disabled one names why). -->
          <button
            v-for="action in cardActions ?? []"
            :key="action.key"
            type="button"
            role="menuitem"
            class="inspector-header-menu-item"
            :class="{ 'is-danger': action.key === 'discard' }"
            :disabled="action.disabled"
            :data-test="`designer-inspector-${action.key.replace('_', '-')}`"
            @click="close(); emit('card-action', action.key)"
          >{{ actionLabel(action) }}</button>
        </template>
      </Dropdown>
    </header>
  </div>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Dropdown from '../../../components/ui/Dropdown.vue'
import IconButton from '../../../components/ui/IconButton.vue'
import { JOIN_KIND_VIEW, flowNodeKindView } from '../../palette/flowNodeKinds'
import { cardCopyId } from '@/features/project/cardIds'
import { isJoinTarget, type InspectorTarget } from './inspectorTarget'
import { useInspectorHeaderPill } from './useInspectorHeaderPill'
import { aiUnavailableTipReason } from '../center/graph/cardStateView'
import AiUnavailableTip from '../center/canvas/AiUnavailableTip.vue'
import { useInspectorTitleEdit } from './useInspectorTitleEdit'

const props = defineProps<{
  target: InspectorTarget
  /** the card's Discard… / Undo discard items now (empty / absent: none). */
  cardActions?: readonly { readonly key: 'discard' | 'discard_cancel'; readonly disabled: boolean; readonly reason: string | null }[] | null
}>()

const emit = defineEmits<{ 'card-action': [key: 'discard' | 'discard_cancel'] }>()

const { t, te } = useI18n()

/** worded as the Canvas card menu words it. */
function actionLabel(action: { readonly key: string; readonly reason: string | null }): string {
  const label = t(`gui.designer.center.card_menu.${action.key}`)
  const reasonKey = action.reason ? `gui.designer.center.card_menu.reasons.${action.reason}` : ''
  return reasonKey && te(reasonKey) ? t('gui.designer.center.card_menu.with_reason', { label, reason: t(reasonKey) }) : label
}

const isJoin = computed(() => isJoinTarget(props.target))
/** the Canvas card's kind display (a bug (B) root: the bug glyph, red accent and name; a join card: its own). */
const kind = computed(() => (isJoin.value ? JOIN_KIND_VIEW : flowNodeKindView(props.target.nodeKind, props.target.docType)))
const kindLabelKey = computed(() => kind.value.labelKey)
const { state, cardState, reviewStatusText, runStatusText, stateText, pill } = useInspectorHeaderPill(() => props.target)
// an AI Unavailable card's pill shows the same bubble as its Canvas card icon, never a title tooltip
const aiTip = computed(() => cardState.value?.key === 'ai_unavailable')
const aiTipLabel = computed(() => (cardState.value ? t(cardState.value.labelKey) : ''))
const aiTipReason = computed(() => aiUnavailableTipReason(cardState.value, t))
const aiTipLine = computed(() => (aiTipReason.value ? `${aiTipLabel.value} · ${aiTipReason.value}` : aiTipLabel.value))
const pillEl = ref<HTMLElement | null>(null)
const aiTipOpen = ref(false)

// ⋯ → Copy ID: the card's full display id (`flowgate.v02test.F74-1`) to the clipboard; while the
// card has no number, the bound document's id as before. Nothing to copy (neither), or no clipboard API (an insecure
// context): the item stays, disabled. The header's `F74-1` chip copies the same full id.
const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
const copyTarget = computed(() => cardCopyId(props.target.cardRef, props.target.docId))
const canCopy = computed(() => !!copyTarget.value && !!clipboard)
/** What was just copied (its Copied shows for a moment): the ⋯ item, the header chip, or the document id item. */
const copiedWhat = ref<'menu' | 'card' | 'doc' | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | null = null

function copyId() {
  void copyText(copyTarget.value, 'menu')
}

async function copyText(text: string | null | undefined, what: 'menu' | 'card' | 'doc') {
  if (!text || !clipboard) return
  try {
    await clipboard.writeText(text)
  } catch {
    return
  }
  copiedWhat.value = what
  if (copiedTimer !== null) clearTimeout(copiedTimer)
  copiedTimer = setTimeout(() => {
    copiedWhat.value = null
  }, 1500)
}

const {
  titleRepeatsKind,
  titleEditable,
  titleEditTooltip,
  editing,
  draft,
  saving,
  composing,
  error,
  editorEl,
  inputEl,
  note,
  openEdit,
  onInputKeydown,
  onTitleKeydown,
} = useInspectorTitleEdit(() => props.target, kindLabelKey)

onScopeDispose(() => {
  if (copiedTimer !== null) clearTimeout(copiedTimer)
})
</script>

<style scoped>
.inspector-header-state-icon { display: inline-flex; width: 16px; height: 16px; }
.inspector-header-state-icon svg { width: 100%; height: 100%; }
.inspector-header-pill.is-intervention::before { display: none; }
/* The size container of the header line: a container query cannot change the layout of the
   container itself, so the narrow two-line rule below queries this frame. */
.inspector-header-frame {
  flex: 0 0 auto;
  min-width: 0;
  container: inspector-header-frame / inline-size;
}
</style>

<style scoped src="./inspectorHeader.css"></style>

<style scoped>
/* 264px Inspector (the 360px Center minimum): the memo label folds to its glyph. */
@container (max-width: 420px) {
  .inspector-header-memo-label {
    display: none;
  }

  .inspector-header-memo {
    padding: 0 6px;
  }
}

/* Narrow Inspector (264px up to 560px), two lines. The title line keeps the icon, kind,
   title, meta, ✎ and ⋯ (DOM order); the line break (::after) and the state line (Read-only, the
   pill, the actions) follow by `order`. The title takes the free room of its line (so the ✎ and ⋯
   stay at its end) and never goes below a few letters; the meta part shares what is left. The pill
   shows its whole label; the actions keep every button whole and wrap.
   the title area does that, the same while editing — it asks the line for no more
   than the title did (a 0 basis, 48px at least), so the input and its note fit in the title's room and the
   line never breaks again. */
@container inspector-header-frame (max-width: 560px) {
  .inspector-header {
    flex-wrap: wrap;
    row-gap: 4px;
    height: auto;
    min-height: 40px;
    padding-top: 6px;
    padding-bottom: 6px;
  }

  .inspector-header::after {
    content: '';
    flex: 0 0 100%;
    order: 1;
    height: 0;
  }

  .inspector-header-gap {
    display: none;
  }

  .inspector-header-title-area.is-editing,
  .inspector-header-title-area {
    flex: 4 1 0;
    min-width: 48px;
    max-width: none;
  }

  .inspector-header-meta {
    flex: 1 1 0;
    max-width: max-content;
  }

  .inspector-header-read-only,
  .inspector-header-pill,
  .inspector-header-actions {
    order: 2;
  }

  .inspector-header-pill {
    max-width: 100%;
  }

  .inspector-header-actions {
    flex: 1 1 0;
    flex-wrap: wrap;
    row-gap: 4px;
    min-width: auto;
    overflow: visible;
  }
}

/* v7 `.action-btn.more`: 28px square at the end of the line. */
.inspector-header-more {
  flex: 0 0 auto;
  font-size: 15px;
  line-height: 1;
}

/* The ⋯ menu items (teleported with the Dropdown; this scope still applies). */
.inspector-header-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 30px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--fg2-theme-r, 5px);
  background: transparent;
  color: var(--fg2-theme-text-2, #c3d3e3);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.inspector-header-menu-item:hover:not(:disabled) {
  background: var(--fg2-hover, #15345a);
}

/* Discard… reads as a change to read twice. */
.inspector-header-menu-item.is-danger:not(:disabled) {
  color: var(--fg2-status-danger-fg, #ff8a8a);
}

.inspector-header-menu-item:disabled {
  color: var(--fg2-theme-muted, #5d738b);
  cursor: default;
}
</style>
