<template>
  <!-- FlowGate Node card (D, look of MirageGlass 03-designer-shell):
       a fixed 176x108 card in a kind-colored frame. The head row holds the kind icon box, the kind
       name and the state; the body holds the one-line title. The handles give Edges an anchor
       (target on the left, source on the right). the earlier change S3: on a node of an editable
       draft (`data.connectable`) they are shown and a connection can be dragged from / to them;
       otherwise they stay invisible and never connectable. `data.issue` marks a node the last
       validation reported. A design card is named like its Palette card.
       no handle dots. On a connectable card a connection ends
       anywhere on the target card — the target handle covers the whole card and takes the pointer
       only while a connection is being dragged (FlowCanvas `is-connecting`). A Design card shows its
       document type's glyph. the earlier implementation (rejection item 3): a connection starts from any side —
       four start strips run along the card's top, right, bottom and left edges (one source handle
       each); the Edge itself is drawn between the facing sides (FlowEdgePath / edgeGeometry.ts).
       A card the last validation reported names the problem on hover (`data.issueText`).
       A Graph card with a run shows a state icon and tooltip (working / awaiting approval / approved);
       pending has no mark. Other states keep their labels. A card waiting for
       its approval offers [승인] in its footer (`data.approvable`; an `approve` event, never the selection or a
       drag). A done card stays Approved while the run is stopped: the waiting successors are the run band's.
       the card attempt's result integration when it needs a look (Awaiting merge ·
       Merging · Merge conflict · Merge failed) only. Merge conflict is a button: it opens the Git tool panel, where the Flow's
       conflict session is resolved (a `conflict` event, never the selection or a drag).
       a held card shows the Hold mark (an open palm in a round frame) at the end of its head row,
       with its tooltip / accessible name. While held, the state text and duplicate Hold chip are hidden.
       a card whose document holds a question still unanswered shows the [Q] mark in its head row.
       (B1): the card only shows its title (the session's, one line) — a click on it is the card's
       selection as anywhere else on the card. The title is edited in the Inspector header (InspectorHeader).
       (mockup v4): every card is exactly 176x108, whatever it shows, so cards line up and the
       Edges meet them evenly. The head row carries the integration states one only looks at (Waiting for merge · Merging ·
       Merge failed) and Not handed off as 18px icons next to the state / Q / Hold marks. The footer is the card's buttons only, all
       icon buttons on one line: its documents on the left; Merge conflict and [Approve] at the right end. Every icon names
       itself on hover and to assistive technology.
       the footer is a 26px strip added below the content and always drawn,
       also on a card with nothing to press: head 32 + title 47 + footer 26 + border 3 = 108. The title stays where it
       was (same top padding); the buttons are 20x20 with a 13px icon. -->
  <div
    class="flow-node-card"
    :class="{ 'is-selected': data.selected, 'is-unknown': kind.key === 'unknown', 'has-issue': data.issue === true, 'has-conflict': data.integration === 'conflict', 'is-join': data.join === true, 'is-discarded': data.discarded === true }"
    :data-discarded="data.discarded ? 'true' : undefined"
    :style="{ '--flow-node-accent': kind.accent }"
    v-bind="subflowRoot"
    data-test="designer-canvas-node"
    :data-node-id="id"
    :data-kind="kind.key"
    :data-line-no="data.line?.lineNo"
    :data-connectable="data.connectable ? 'true' : 'false'"
    :data-issue="data.issue ? 'true' : 'false'"
    :title="data.issue && data.issueText ? data.issueText : undefined"
  >
    <Handle
      type="target"
      :position="Position.Left"
      :connectable="data.connectable === true"
      class="flow-node-handle"
      :class="{ 'is-connectable': data.connectable, 'flow-node-drop': data.connectable }"
    />
    <div class="flow-node-head">
      <span class="flow-node-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <path :d="kind.icon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <span class="flow-node-kind" data-test="designer-canvas-node-kind">{{ t(kindLabelKey) }}</span>
      <!-- the card number right after the kind name (`work #3`); its hover names the short id. -->
      <span v-if="data.cardLocal" class="flow-node-no" :title="data.cardShort" data-test="designer-canvas-node-no">{{ data.cardLocal }}</span>
      <!-- a work card the project's chat or a pull made: its mark right before the state, its name on hover. -->
      <span v-if="data.source" class="flow-node-mark" :class="`flow-node-mark--${data.source}`" role="img" :aria-label="sourceTitle" :title="sourceTitle"
        data-test="designer-canvas-node-source" :data-source="data.source">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="CARD_MARK_ICONS[data.source]" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <!-- an AI Unavailable card's icon shows its bubble (AiUnavailableTip) on hover and keyboard focus, never a
           title tooltip; its screen reader label is the bubble's first line. -->
      <span v-if="!data.hold && !data.discarded && !data.commandCard && headerState && headerGlyph" ref="stateBadge" class="flow-node-state is-card is-icon"
        :class="`flow-node-state--${headerGlyph!.tone}`" role="img" :aria-label="aiTip && aiTipReason ? aiTipLine : headerTitle"
        :title="aiTip ? undefined : headerTitle" :data-test="data.gateState ? 'designer-canvas-node-gate-state' : data.cardState ? 'designer-canvas-node-card-state' : 'designer-canvas-node-state'"
        :data-state="headerState.key" :data-phase="data.cardState?.phase"
        :tabindex="aiTip ? 0 : undefined" :aria-describedby="aiTip && aiTipOpen ? aiTipId : undefined"
        @mouseenter="aiTipOpen = aiTip" @mouseleave="aiTipOpen = false" @focus="aiTipOpen = aiTip" @blur="aiTipOpen = false">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="headerIcon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <!-- how far the inside of a subflow card is: an icon only, its name on hover. -->
      <span v-if="subflowMark" class="flow-node-mark" :class="[`flow-node-mark--${subflowMark.tone}`, { 'is-spinning': subflowMark.spinning }]"
        role="img" :aria-label="subflowMark.label" :title="subflowMark.label" data-test="designer-canvas-node-subflow-state" :data-state="data.subflow?.state">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="subflowMark.icon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <AiUnavailableTip v-if="aiTip" :open="aiTipOpen" :anchor="stateBadge" :label="aiTipLabel" :reason="aiTipReason" :id="aiTipId" />
      <!-- A command card's state is how its last run ended: the same head-row icon as any card state (shown only, never
           pressed); the words are its hover. -->
      <span v-if="!data.hold && !data.discarded && data.commandCard?.run" class="flow-node-state is-card is-icon"
        :class="`flow-node-state--${data.commandCard.run.tone}`" role="img" :aria-label="commandRunTitle"
        :title="commandRunTitle" data-test="designer-canvas-node-command-run"
        :data-glyph="data.commandCard.run.glyph">
        <svg viewBox="0 0 24 24" aria-hidden="true" :class="{ 'is-spinning': data.commandCard.run.glyph === 'running' }">
          <path :d="COMMAND_RUN_ICONS[data.commandCard.run.glyph]" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
      <span v-if="data.bodyUnreadable" class="flow-node-body-warning" role="img" :aria-label="t('gui.card.bodyUnreadable')" :title="t('gui.card.bodyUnreadable')" data-test="designer-canvas-node-body-warning">⚠</span>
      <!-- the [Q] tells whose turn it is — AI answering (blue, a pulsing ring) or Waiting for human answer
           (orange); without the server's word (an older server) the single mark as before. No new option. -->
      <span
        v-if="data.question"
        class="flow-node-question"
        :class="{ 'is-ai': data.questionState === 'ai_answering', 'is-human': data.questionState === 'awaiting_human' }"
        role="img"
        :aria-label="questionTitle"
        :title="questionTitle"
        data-test="designer-canvas-node-question-icon"
        :data-question-state="data.questionState"
      >Q</span>
      <!-- Waiting for merge / Merging / Merge conflict / Merge failed: shown only, never pressed (Merge conflict is also the footer's button).
           the conflicting card carries the conflict mark in its head too. -->
      <span
        v-if="data.integration"
        class="flow-node-mark"
        :class="[`flow-node-mark--${integrationTone}`, { 'is-spinning': data.integration === 'integrating' }]"
        role="img"
        :aria-label="integrationTitle"
        :title="integrationTitle"
        data-test="designer-canvas-node-integration"
        :data-integration="data.integration"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="integrationIcon" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="flow-node-sr">{{ integrationLabel }}</span>
      </span>
      <!-- an earlier attempt's uncommitted changes this attempt did not take (kept, not carried). -->
      <span
        v-if="data.uncarried"
        class="flow-node-mark flow-node-mark--warning"
        role="img"
        :aria-label="uncarriedTitle"
        :title="uncarriedTitle"
        data-test="designer-canvas-node-uncarried"
        :data-files="data.uncarried.files"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="CARD_MARK_ICONS.uncarried" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="flow-node-sr">{{ uncarriedLabel }}</span>
      </span>
      <!-- a discarded card: the "⊘ 폐기됨" mark at the end of its head row (no state, no Hold). -->
      <span
        v-if="data.discarded"
        class="flow-node-discarded"
        :title="t('gui.designer.center.discarded_icon')"
        data-test="designer-canvas-node-discarded"
      >{{ t('gui.designer.center.discarded') }}</span>
      <span
        v-if="data.hold"
        class="flow-node-hold"
        role="img"
        :aria-label="t('gui.designer.center.hold_icon')"
        :title="t('gui.designer.center.hold_icon')"
        data-test="designer-canvas-node-hold-icon"
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path :d="FLOW_NODE_HOLD_ICON" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
    </div>
    <div class="flow-node-body">
      <p
        v-if="showTitle"
        class="flow-node-title"
        :title="data.cardShort ? `${data.cardShort} · ${data.title}` : data.title"
        data-test="designer-canvas-node-title"
      >{{ data.title }}</p>
      <div v-if="data.subflow?.role === 'card'" class="flow-node-progress" data-test="designer-canvas-node-progress">
        <span class="flow-node-progress-track" aria-hidden="true"><i :style="{ width: subflowPercent }" /></span>{{ data.subflow.done }}/{{ data.subflow.cards }}
      </div>
    </div>
    <div class="flow-node-footer" data-test="designer-canvas-node-footer">
      <div class="flow-node-documents">
        <!-- A command card has no document: its footer holds the ✎ that opens its commands window (dashed while it holds
             none). -->
        <button v-if="data.commandCard" type="button"
          class="flow-node-document nodrag nopan" :class="{ 'is-empty': data.commandCard.count.params.count === 0 }"
          :title="commandEditTitle" :aria-label="commandEditTitle" :disabled="!data.commandCardRef"
          data-test="designer-canvas-node-command-edit" :data-empty="data.commandCard.count.params.count === 0 ? 'true' : 'false'"
          @pointerdown.stop @mousedown.stop @dblclick.stop @keydown.stop @keyup.stop
          @click.stop="openCommands">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="COMMAND_EDIT_ICON"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
        <button v-if="data.subflow?.role === 'card'" type="button" class="flow-node-document nodrag nopan"
          :title="t('gui.designer.center.subflow.open')" :aria-label="t('gui.designer.center.subflow.open')"
          data-test="designer-canvas-node-open-subflow"
          @pointerdown.stop @mousedown.stop @dblclick.stop @keydown.stop @keyup.stop @click.stop="emit('open-subflow', id)">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
        <!-- the start and end cards of a subflow's inside lead back to the main Canvas (「열기」 mirrored). -->
        <button v-if="data.subflow?.role === 'start' || data.subflow?.role === 'end'" type="button" class="flow-node-document nodrag nopan"
          :title="t('gui.designer.center.subflow.back_to_main')" :aria-label="t('gui.designer.center.subflow.back_to_main')"
          data-test="designer-canvas-node-open-main"
          @pointerdown.stop @mousedown.stop @dblclick.stop @keydown.stop @keyup.stop @click.stop="emit('open-main')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 4H4v6 M4 4l9 9 M6 14v5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V7a1 1 0 0 0-1-1h-5"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
        <button v-for="doc in data.documents" :key="cardDocumentButtonKey(doc)" type="button"
          class="flow-node-document nodrag nopan" :class="{ 'is-empty': doc.empty }"
          :title="documentLabel(doc)" :aria-label="documentLabel(doc)"
          data-test="designer-canvas-node-document" :data-doc-id="doc.docId" :data-report="doc.report" :data-scenario="doc.scenario ? 'true' : 'false'" :data-brief="doc.brief ? 'true' : undefined"
          :data-empty="doc.empty ? 'true' : 'false'"
          @pointerdown.stop @mousedown.stop @dblclick.stop @keydown.stop @keyup.stop
          @click.stop="emit('open-document', doc.scenario ? { nodeId: id, docId: doc.docId, scenario: true } : doc.brief ? { nodeId: id, docId: doc.docId, brief: true } : { nodeId: id, docId: doc.docId })">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path
            :d="documentIcon(doc)"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
        <!-- A chat, pull or join card has no document: its button opens its reflection (dashed while a join has not run). -->
        <button v-if="data.reflection" type="button"
          class="flow-node-document nodrag nopan" :class="{ 'is-empty': data.reflection.empty }"
          :title="t('gui.reflection_window.open_card')" :aria-label="t('gui.reflection_window.open_card')" :disabled="!data.reflection.stored"
          data-test="designer-canvas-node-reflection" :data-empty="data.reflection.empty ? 'true' : 'false'"
          @pointerdown.stop @mousedown.stop @dblclick.stop @keydown.stop @keyup.stop
          @click.stop="emit('open-document', { nodeId: id, docId: '', reflection: true })">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="CARD_DOCUMENT_ICONS.reflection"
            fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
        </button>
      </div>
      <!-- merge conflict (a `conflict` event, never the selection or a drag). It opens
           the card's 'Merge · Conflict' Inspector tab (DesignerCenter), no longer the Git tool panel; same place and size. -->
      <button v-if="showConflict" type="button"
        class="flow-node-action flow-node-conflict nodrag nopan" :title="conflictTitle" :aria-label="conflictTitle"
        data-test="designer-canvas-node-conflict"
        @pointerdown.stop @mousedown.stop @dblclick.stop @click.stop="emit('conflict', id)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="CARD_MARK_ICONS.conflict"
          fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
      </button>
      <button v-if="data.cancelable" type="button" class="flow-node-action flow-node-cancel nodrag nopan"
        :disabled="data.approving || data.approvalBlocked || !data.gateAttemptId" :title="t('gui.inspector.gateCard.cancel')" :aria-label="t('gui.inspector.gateCard.cancel')"
        data-test="designer-canvas-node-cancel" @pointerdown.stop @mousedown.stop @dblclick.stop @click.stop="cancelAttempt = data.gateAttemptId ?? null">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" /></svg>
      </button>
      <ConfirmDialog :open="cancelAttempt !== null" :title="t('gui.inspector.gateCard.cancel_dialog.title')" :message="t('gui.inspector.gateCard.cancel_dialog.message')"
        :confirm-label="t('gui.inspector.gateCard.cancel')" :cancel-label="t('gui.inspector.gateCard.cancel_dialog.keep')"
        @cancel="cancelAttempt = null" @confirm="confirmCancel" />
      <button v-if="showApprove" type="button"
        class="flow-node-action flow-node-approve nodrag nopan" :disabled="data.approving || data.approvalBlocked"
        :title="approveTitle" :aria-label="approveTitle"
        data-test="designer-canvas-node-approve" @pointerdown.stop @mousedown.stop @dblclick.stop @click.stop="emit('approve', id)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="CARD_MARK_ICONS.approve"
          fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg>
      </button>
    </div>
    <Handle
      v-for="side in LINK_SIDES"
      :id="side.id"
      :key="side.id"
      type="source"
      :position="side.position"
      :connectable="data.connectable === true"
      class="flow-node-handle"
      :class="{ 'is-connectable': data.connectable, 'flow-node-link': data.connectable, [`flow-node-link-${side.id}`]: data.connectable }"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { useI18n } from 'vue-i18n'
import { isDefaultCardTitle } from '../../cardDefaultTitle'
import { Handle, Position } from '@vue-flow/core'
import { FLOW_NODE_HOLD_ICON, HEADER_GLYPHS, JOIN_KIND_VIEW, flowNodeKindView, flowNodeStateDisplay, flowNodeHeaderIcon } from '@/features/palette/flowNodeKinds'
import { openCommandCardWindow } from '../../inspector/features/commandCard/useCommandCardWindows'
import type { FlowGateNodeData } from './vueFlowMapping'
import { cardDocumentButtonKey, type CardDocumentButton, type CardDocumentOpen } from './cardDocumentButtons'
import { aiUnavailableTipReason, cardStateTitle } from '../graph/cardStateView'
import AiUnavailableTip from './AiUnavailableTip.vue'
import { documentTitleShown } from '@/features/documentWindow/documentWindowModel'

const props = defineProps<{
  id: string
  data: FlowGateNodeData
}>()

const emit = defineEmits<{
  /** the card's merge conflict was pressed (the Git tool panel resolves it). */
  conflict: [nodeId: string]
  /** a subflow card's 「열기」. */
  'open-subflow': [nodeId: string]
  /** 「메인으로」 of a subflow's start or end card. */
  'open-main': []
  approve: [nodeId: string]
  cancel: [nodeId: string, attemptId: string]
  'open-document': [document: CardDocumentOpen]
}>()

const cancelAttempt = ref<string | null>(null)
watch(() => `${props.id}/${props.data.gateAttemptId}/${props.data.cancelable}`, () => { cancelAttempt.value = null })
function confirmCancel() {
  const attempt = cancelAttempt.value
  cancelAttempt.value = null
  if (attempt && attempt === props.data.gateAttemptId && props.data.cancelable && !props.data.approving) emit('cancel', props.id, attempt)
}

/** The four start strips of a connectable card, one source handle per side. */
const LINK_SIDES = [
  { id: 'top', position: Position.Top },
  { id: 'right', position: Position.Right },
  { id: 'bottom', position: Position.Bottom },
  { id: 'left', position: Position.Left },
] as const

/** Card document buttons: same rounded, stroke-2 glyph family as the head row's kind icons. */
const CARD_DOCUMENT_ICONS = {
  instruction: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M9 13h6 M9 17h4',
  report: 'M9 4H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2 M9 3h6v3H9z M9 14l2 2l4-4',
  // the test card's scenario — a checkbox list, apart from the report's clipboard with a check.
  scenario: 'M3.5 6.5l1.5 1.5l3-3 M3.5 14.5l1.5 1.5l3-3 M12 7h8 M12 15h8 M12 19h5',
  // the reflection: a page with a plus over a minus, as a diff.
  reflection: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M12 10v5 M9.5 12.5h5 M9.5 18h5',
} as const
function documentIcon(doc: CardDocumentButton): string {
  // the test card's Instruction wears the work card's instruction icon.
  return doc.scenario ? CARD_DOCUMENT_ICONS.scenario : doc.brief ? CARD_DOCUMENT_ICONS.instruction : doc.report ? CARD_DOCUMENT_ICONS.report : CARD_DOCUMENT_ICONS.instruction
}

/** the integration / Not handed over marks and the footer's action glyphs (mockup v4). Merge failed is a merge
 * with a cross — never the card state Error's circled cross, so the two stay apart. */
const CARD_MARK_ICONS = {
  // (mockup v7): a waiting merge is an hourglass; its tooltip names the card it waits for.
  pending: 'M6 3h12 M6 21h12 M7 3c0 5 10 6 10 9s-10 4-10 9 M17 3c0 5-10 6-10 9s10 4 10 9',
  integrating: 'M21 12a9 9 0 1 1-3-6.7 M21 4v5h-5',
  failed: 'M5 3v4l6 6v8 M17 3v4l-6 6 M15 16l5 5 M20 16l-5 5',
  conflict: 'M6 3v5l12 8v5 M18 3v5L6 16v5 M3 3h6 M15 3h6',
  uncarried: 'M3 13h5l1.5 3h5L16 13h5 M5 13l2-8h10l2 8v6H5z M4 4l16 16',
  approve: 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z M8.5 12l2.5 2.5l4.5-5',
  // where a work card came from: a speech bubble (the project's chat), an arrow into a tray (a pull).
  chat: 'M4 5h16v11H10l-4 4v-4H4z',
  pull: 'M12 4v11 M7 11l5 5 5-5 M5 20h14',
} as const

const SUBFLOW_RUNNING_ICON = 'M12 3a9 9 0 1 0 9 9'

const { t } = useI18n()
// whose turn heads the tooltip (the card state's own words), then each question as before.
const QUESTION_TURN_LABELS = { ai_answering: 'answering_ai', awaiting_human: 'waiting_human_answer' } as const
const questionTitle = computed(() => {
  const items = (props.data.questionWait ?? []).map(item => {
    const state = ['pending', 'dispatched', 'failed', 'user_decision'].includes(item.state) ? item.state : 'pending'
    return [`Q${item.seq}`, t(`gui.inspector.qna.wait_${state}`), item.code, item.message].filter(Boolean).join(' · ')
  }).join('\\n') || t('gui.inspector.qna.wait_pending')
  const turn = props.data.questionState ? QUESTION_TURN_LABELS[props.data.questionState] : null
  return turn ? `${t(`gui.designer.center.card_states.${turn}`)}\\n${items}` : items
})

function documentLabel(doc: CardDocumentButton): string {
  // a blank Instruction opens its write window.
  if (doc.brief && doc.empty) return t('gui.designer.center.card_document_brief_blank', { kind: t('gui.designer.center.card_document_brief') })
  const kind = doc.scenario ? t('gui.designer.center.card_document_scenario')
    : doc.brief ? t('gui.designer.center.card_document_brief') : doc.docType ?? t('gui.designer.center.document')
  // the Scenario button's title never shows a stored 「Instruction」 role (an old TS kept in the instruction slot).
  const shownTitle = doc.scenario ? documentTitleShown(doc.title, 'TS', t('gui.document_window.scenario_title')) ?? doc.docId
    : doc.brief ? doc.title || kind : doc.title
  const label = t('gui.designer.center.open_card_document', { kind, title: shownTitle })
  return doc.empty ? t('gui.designer.center.card_document_empty', { label }) : label
}

// the same kind display as the Inspector header (a B root is a bug).
// a join card has its own glyph, color and name (it is no work card: no document, no AI).
const kind = computed(() => (props.data.join ? JOIN_KIND_VIEW : flowNodeKindView(props.data.kind, props.data.docType)))
const kindLabelKey = computed(() => kind.value.labelKey)
const sourceTitle = computed(() => (props.data.source ? t(`gui.designer.lines.${props.data.source}_card`) : undefined))
/** A command card's ✎ (a pencil, as the head row's Modified glyph) and its head-row run icons. */
const COMMAND_EDIT_ICON = 'M4 16v4h4L20 8l-4-4L4 16z M13 7l4 4'
const COMMAND_RUN_ICONS = {
  running: CARD_MARK_ICONS.integrating,
  check: HEADER_GLYPHS.check,
  warning: HEADER_GLYPHS.warning,
  error: HEADER_GLYPHS.error,
} as const
const commandEditTitle = computed(() => {
  const view = props.data.commandCard
  return view ? `${t('gui.designer.center.command_card.edit')} · ${t(view.count.key, view.count.params)}` : undefined
})
const commandRunTitle = computed(() => {
  const run = props.data.commandCard?.run
  return run ? t('gui.designer.center.command_card.run_title', { no: run.runNo, result: t(run.key, run.params) }) : undefined
})
function openCommands() {
  if (props.data.commandCardRef) openCommandCardWindow(props.data.commandCardRef, 'commands')
}
// A subflow card shows its own mark; its `state` is for its arrows only.
const state = computed(() => (props.data.subflow ? null : flowNodeStateDisplay(props.data.state)))

/** What a subflow card, its start and its end add to the card's root: their classes, and the card a drop goes into. */
const subflowRoot = computed(() => {
  const subflow = props.data.subflow
  if (!subflow) return {}
  const isCard = subflow.role === 'card'
  return {
    class: {
      'has-conflict': subflow.state === 'conflict', 'is-subflow-kind': true, 'is-subflow': isCard,
    },
    'data-subflow-drop': isCard ? props.id : undefined,
  }
})

/** A subflow card's state mark: icon, tone and name (a waiting one has none). */
const SUBFLOW_MARKS = {
  conflict: { icon: CARD_MARK_ICONS.conflict, tone: 'danger', spinning: false },
  merging: { icon: SUBFLOW_RUNNING_ICON, tone: 'info', spinning: true },
  intervention: { icon: HEADER_GLYPHS.intervention, tone: 'warning', spinning: false },
  running: { icon: SUBFLOW_RUNNING_ICON, tone: 'info', spinning: true },
  done: { icon: HEADER_GLYPHS.check, tone: 'success', spinning: false },
} as const
const subflowMark = computed(() => {
  const state = props.data.subflow?.state
  if (!state || !Object.prototype.hasOwnProperty.call(SUBFLOW_MARKS, state)) return null
  return { ...SUBFLOW_MARKS[state as keyof typeof SUBFLOW_MARKS], label: t(`gui.designer.center.subflow.states.${state}`) }
})
const subflowPercent = computed(() => {
  const { cards = 0, done = 0 } = props.data.subflow ?? {}
  return `${cards > 0 ? Math.round((done / cards) * 100) : 0}%`
})

const headerState = computed(() => props.data.gateState ?? (props.data.cardState ? props.data.cardState.key === 'pending' ? null : props.data.cardState : state.value ? {
  ...state.value, labelKey: `gui.designer.center.node_states.${state.value.key}`, reason: null,
} : null))
const headerGlyph = computed(() => flowNodeHeaderIcon(headerState.value))
const headerIcon = computed(() => headerGlyph.value?.path)
/** the state's name in the icon's tooltip; with broken cases left on a test card it carries their count. */
const headerLabel = computed(() => {
  const shown = headerState.value
  if (!shown) return ''
  const params = props.data.gateState ? undefined : props.data.cardState?.labelParams
  return params ? t(shown.labelKey, params) : t(shown.labelKey)
})
const headerTitle = computed(() => {
  const shown = headerState.value
  if (!shown) return undefined
  // a failed AI call's short cause is a sentence of its own, worded as the Inspector words it
  // (cardStateReasonText); any other reason as sent.
  return cardStateTitle(headerLabel.value, shown, t)
})
// the AI Unavailable card state's bubble — "AI Unavailable · <cause>" and where the cause is seen
const aiTip = computed(() => !props.data.gateState && props.data.cardState?.key === 'ai_unavailable')
const aiTipLabel = computed(() => (headerState.value ? t(headerState.value.labelKey) : ''))
const aiTipReason = computed(() => aiUnavailableTipReason(headerState.value, t))
const aiTipLine = computed(() => (aiTipReason.value ? `${aiTipLabel.value} · ${aiTipReason.value}` : aiTipLabel.value))
const aiTipId = computed(() => `ai-unavailable-tip-${props.id}`)
const stateBadge = ref<HTMLElement | null>(null)
const aiTipOpen = ref(false)

/** the Not handed over mark's name and its hover sentence (a count that could not be read is said so). */
const uncarriedLabel = computed(() => {
  const value = props.data.uncarried
  if (!value) return ''
  return value.unknown && value.files === 0
    ? t('gui.designer.center.uncarried.flag_unknown')
    : t('gui.designer.center.uncarried.flag', { files: value.files })
})
const uncarriedTitle = computed(() => {
  const value = props.data.uncarried
  if (!value) return undefined
  const base = t('gui.designer.center.uncarried.title', { attempts: value.attempts, files: value.files })
  const sentence = value.unknown ? `${base} ${t('gui.designer.center.uncarried.unknown')}` : base
  return `${uncarriedLabel.value} · ${sentence}`
})

/** The head row's integration mark (Merge conflict is the footer's button instead). */
const integrationLabel = computed(() => props.data.integration ? t(`gui.designer.center.integration.${props.data.integration}`) : '')
const integrationTitle = computed(() => {
  if (props.data.verificationFailed) return `${integrationLabel.value} · ${t('gui.designer.center.integration.verification_failed')}`
  // a waiting merge says what it waits for — the named card's conflict, else its turn.
  if (props.data.integration === 'pending') {
    return props.data.integrationBlockedTitle
      ? t(props.data.integrationBlockedConflict ? 'gui.designer.center.integration.waiting_for' : 'gui.designer.center.integration.waiting_behind', { title: props.data.integrationBlockedTitle })
      : t('gui.designer.center.integration.waiting_turn')
  }
  if (props.data.integration === 'conflict') return conflictTitle.value
  return integrationLabel.value
})
const integrationTone = computed(() => props.data.integration === 'failed' || props.data.integration === 'conflict' ? 'danger' : 'info')
const integrationIcon = computed(() => props.data.integration === 'failed' ? CARD_MARK_ICONS.failed
  : props.data.integration === 'conflict' ? CARD_MARK_ICONS.conflict
    : props.data.integration === 'integrating' ? CARD_MARK_ICONS.integrating : CARD_MARK_ICONS.pending)

const showConflict = computed(() => props.data.integration === 'conflict' || props.data.subflow?.state === 'conflict')
const conflictTitle = computed(() => props.data.subflow ? t('gui.designer.center.integration.conflict') : `${t('gui.designer.center.integration.conflict')} · ${t('gui.designer.center.integration.open_conflict')}`)
const showApprove = computed(() => props.data.gateState?.key === 'waiting_confirm' && props.data.approvable === true)
const approveTitle = computed(() => {
  const label = t('gui.inspector.gateCard.confirm')
  return props.data.approvalReason ? `${label} · ${t(props.data.approvalReason)}` : label
})

/** The title is shown unless it only repeats the kind name of the head row. */
const showTitle = computed(() => !isDefaultCardTitle(props.data.title, kindLabelKey.value))
</script>

<style scoped src="./flowNodeCard.css"></style>
