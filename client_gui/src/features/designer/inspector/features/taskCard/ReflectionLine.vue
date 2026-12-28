<template>
  <!-- the Work card's third documents tab line, Commit reflection (below Instruction · Report): `name · summary · buttons`. Only View and
       Download exist. The other places of the lines above stay as blanks of the same size and in the same order, so the
       button column is the one of Mockup v2: [Upload ·] Download | [AI] [✎] [History] View | [Approve/Reject]. `decisionLayout` follows
       the lines above (they carry the approve / reject button on a task card): the group sits in the buttons then, ✎
       before the history, and the second divider and the approve place close the line; otherwise ✎ follows View.
       `alone`: no document line stands above, so no blank is kept and the two buttons sit side by side.
       The summary is the reflection's own wording with the M / A / D badges in their colours. A card with no commit says
       so and both buttons are off. "Not recorded n" goes to the line's second row so the summary keeps its whole width
       (its full text is also its title). View only: nothing here edits. -->
  <div class="reflection-line" data-test="inspector-reflection-line" :data-empty="noCommit ? 'true' : 'false'">
    <InspectorSlotRow
      kind="document"
      :name="t(k('name'))"
      :openable="!noCommit"
      :state="stateView"
      :decision-layout="decisionLayout || alone"
      data-slot="reflection"
      @open="open"
    >
      <template #summary>
        <span class="reflection-line-summary" :title="summaryText ?? undefined" data-test="inspector-slot-summary">
          <template v-if="summary">{{ reflectionSummaryWords(summary, t) }}<ReflectionChangeBadge v-for="kind in kinds" :key="kind.type" class="reflection-line-kind" :type="kind.type" :count="kind.n" data-test="inspector-reflection-kind" /></template>
          <template v-else>{{ summaryText }}</template>
        </span>
      </template>
      <template v-if="unrecordedLabel" #detail>
        <span class="reflection-line-unrecorded" :title="unrecordedLabel" data-test="inspector-reflection-unrecorded">{{ unrecordedLabel }}</span>
      </template>
      <template #io>
        <span class="reflection-line-io" data-test="reflection-line-io">
          <IconButton v-if="!alone" :label="t('gui.document_io.upload')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" aria-hidden="true" />
          <span class="reflection-line-slot" :title="downloadTitle">
            <IconButton :label="t(k('zip'))" :title="downloadTitle" variant="secondary" size="sm" class="reflection-line-download" :disabled="noCommit || busy" :aria-busy="busy ? 'true' : undefined" data-test="inspector-reflection-download" @click="download">
              <span v-if="busy" class="reflection-line-spinner" aria-hidden="true" />
              <svg v-else viewBox="0 0 256 256" fill="currentColor" aria-hidden="true" focusable="false"><path :d="DOWNLOAD_PATH" /></svg>
            </IconButton>
          </span>
          <span v-if="!alone" class="reflection-line-divider document-io-divider" role="separator" aria-orientation="vertical" />
        </span>
      </template>
      <template v-if="!alone">
        <IconButton :label="t('gui.designer.inspector.slot.actions.ai_invoke')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" aria-hidden="true" />
        <IconButton v-if="decisionLayout && editable" :label="t('gui.designer.inspector.slot.edit')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" aria-hidden="true" />
        <IconButton :label="t('gui.designer.inspector.slot.history')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" aria-hidden="true" />
      </template>
      <InspectorOpenButton :title="viewTitle" :disabled="noCommit" data-test="inspector-reflection-open" @click="open" />
      <IconButton v-if="!alone && !decisionLayout && editable" :label="t('gui.designer.inspector.slot.edit')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" aria-hidden="true" />
      <span v-if="!alone && decisionLayout" class="reflection-line-decision" aria-hidden="true">
        <span class="reflection-line-decision-divider" />
        <IconButton :label="t('gui.designer.inspector.slot.history')" variant="secondary" size="sm" class="reflection-line-blank" disabled tabindex="-1" />
      </span>
    </InspectorSlotRow>
  </div>
</template>

<script setup lang="ts">
// The numbers come from the summary API (GET …/reflections/summary), never counted here.
import { computed, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '@/components/ui/IconButton.vue'
import {
  ReflectionChangeBadge, reflectionEmpty, reflectionKindCounts, reflectionSummaryText, reflectionSummaryWords,
  reflectionZipDownload, useReflectionSummary,
} from '@/features/reflectionWindow'
import { inspectorCardNodeKey, type InspectorTarget } from '../../inspectorTarget'
import { openCardReflection } from '../../openDocument'
import { useInspectorEvents } from '../../useInspectorResource'
import InspectorOpenButton from '../../parts/InspectorOpenButton.vue'
import InspectorSlotRow from '../../parts/InspectorSlotRow.vue'

const props = withDefaults(defineProps<{
  target: InspectorTarget
  editable: boolean
  /** The lines above carry the approve / reject button: this line keeps the same button places (TaskSlots decides). */
  decisionLayout?: boolean
  /** No document line stands above this one: only its own two buttons are placed. */
  alone?: boolean
}>(), { decisionLayout: true, alone: false })

const { t } = useI18n()
const k = (key: string) => `gui.reflection_window.line.${key}`

/** Phosphor Icons `download-simple` (regular, 256 viewBox; MIT), as the document lines' [다운로드]. */
const DOWNLOAD_PATH =
  'M224,144v64a8,8,0,0,1-8,8H40a8,8,0,0,1-8-8V144a8,8,0,0,1,16,0v56H208V144a8,8,0,0,1,16,0Zm-101.66,5.66a8,8,0,0,0,11.32,0l40-40a8,8,0,0,0-11.32-11.32L136,124.69V32a8,8,0,0,0-16,0v92.69L93.66,98.34a8,8,0,0,0-11.32,11.32Z'

const card = () => {
  const nodeKey = inspectorCardNodeKey(props.target)
  return nodeKey ? { flowId: props.target.flowId, nodeKey } : null
}
// the card's run moves (a commit is made while it runs, the merge when it ends): the summary is read again
const moved = () => {
  const run = props.target.nodeRun
  return [run?.status, run?.attemptId, run?.integrationStatus, run?.finishedAt, run?.resultDocId].join('|')
}
const { summary, error, reload } = useReflectionSummary(card, moved)
// a commit can be made with no run movement at all (a stopped card's report approved from this panel is
// committed at the approval), so a document decision or a document change of the Flow reads the summary again.
useInspectorEvents(
  () => (card() ? { projectId: props.target.projectId, flowId: props.target.flowId, docId: null } : null),
  {
    events: ['doc_review_status_changed', 'graph_canvas_changed'],
    matches: (frame, scope) => frame.groupId === scope.flowId || frame.payload.flow_id === scope.flowId,
    changed: reload,
  },
)

const noCommit = computed(() => summary.value === null || reflectionEmpty(summary.value))
const busy = ref(false)
const downloadFailed = ref(false)
let resetTimer: ReturnType<typeof setTimeout> | undefined

/** The M / A / D numbers of the summary, for the coloured badges. */
const kinds = computed(() => (summary.value ? reflectionKindCounts(summary.value) : []))

/** The summary as one text (its tooltip, and the words of a card with no commit or a failed read). */
const summaryText = computed(() => {
  const value = summary.value
  if (!value) return error.value ? t(`gui.reflection_window.error.${error.value}`) : null
  return reflectionSummaryText(value, t)
})

/** A failed download says so for a moment; a failed read says so. */
const stateView = computed(() => {
  if (downloadFailed.value) return { label: t(k('download_failed')), tone: 'danger' as const }
  if (error.value) return { label: t(k('read_failed')), tone: 'danger' as const }
  return null
})

/** "Not recorded n" while some commit of the card could not be recorded: drawn on the second row, under the summary. */
const unrecordedLabel = computed(() => {
  const value = summary.value
  return value && value.unrecordedCount > 0 ? t(k('unrecorded'), { n: value.unrecordedCount }) : null
})

// the words of a card that has no commit (read, and empty); while it is not read the buttons only wait
const nothingYet = computed(() => reflectionEmpty(summary.value))
const viewTitle = computed(() => (nothingYet.value ? t(k('none')) : t(k('view'))))
const downloadTitle = computed(() => (nothingYet.value ? t(k('none')) : t(k('zip'))))

function open(): void {
  if (!noCommit.value) openCardReflection(props.target)
}

async function download(): Promise<void> {
  const cardRef = card()
  if (!cardRef || noCommit.value || busy.value) return
  busy.value = true
  try {
    await reflectionZipDownload(cardRef.flowId, cardRef.nodeKey)
  } catch {
    downloadFailed.value = true
    clearTimeout(resetTimer)
    resetTimer = setTimeout(() => { downloadFailed.value = false; reload() }, 4000)
  } finally {
    busy.value = false
  }
}

onBeforeUnmount(() => clearTimeout(resetTimer))
</script>

<style scoped>
/* the same width as the lines above, and the container its narrow-list rules look for */
.reflection-line {
  min-width: 0;
  container-type: inline-size;
}

/* the summary of the row (its own: the row's summary style does not reach a slot's content) */
.reflection-line-summary {
  flex: 1 1 0;
  width: 0;
  min-width: 0;
  overflow: hidden;
  color: var(--fg2-theme-muted, #9cb1c7);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reflection-line-kind {
  margin-left: 4px;
  vertical-align: baseline;
}

/* "Not recorded n" on the second row: the warning tone of the slot state badge */
.reflection-line-unrecorded {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  height: 18px;
  box-sizing: border-box;
  padding: 0 7px;
  overflow: hidden;
  border: 1px solid var(--fg2-theme-warn-line, #7b5a17);
  border-radius: var(--fg2-control-radius-pill, 999px);
  background: var(--fg2-theme-warn-bg, #3b2a0d);
  color: var(--fg2-theme-warn, #ffc75d);
  font-size: var(--fg2-theme-fs-xs, 10.5px);
  font-weight: 700;
  line-height: 1;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reflection-line-io {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
}

.reflection-line-slot {
  display: inline-flex;
}

/* the places of the buttons this line does not have: same size, nothing drawn, nothing to press */
.reflection-line-blank {
  visibility: hidden;
  pointer-events: none;
}

.reflection-line-download :deep(svg) {
  width: 15px;
  height: 15px;
}

.reflection-line-divider {
  align-self: center;
  width: 1px;
  height: 18px;
  margin: 0 1px 0 2px;
  background: var(--fg2-line-strong);
}

/* the second divider and the approve / reject place at the end of the line (as InspectorDocumentDecision's) */
.reflection-line-decision {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 6px;
}

.reflection-line-decision-divider {
  flex: 0 0 1px;
  width: 1px;
  height: 20px;
  margin: 0 3px;
  background: var(--fg2-theme-line-strong, #34465b);
  opacity: 0.9;
}

@media (max-width: 520px) {
  .reflection-line-decision {
    gap: 4px;
  }

  .reflection-line-decision-divider {
    height: 18px;
    margin: 0 2px;
  }
}

.reflection-line-spinner {
  width: 12px;
  height: 12px;
  box-sizing: border-box;
  border: 2px solid var(--fg2-theme-line-strong, rgba(140, 192, 255, 0.3));
  border-top-color: currentColor;
  border-radius: 50%;
  animation: reflection-line-spin 0.7s linear infinite;
}

@keyframes reflection-line-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
