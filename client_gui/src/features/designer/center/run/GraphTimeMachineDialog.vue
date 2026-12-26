<template>
  <!-- the Graph Time Machine of a done card (WP answer 3: its entry is the card's context menu).
       Before it runs, the confirmation names the card it starts from and says that the cards below it are the server's
       to find by the execution history (never the shown Graph or its draft); a confirmation whose basis changed, or a
       card that cannot be rewound now, says so (`notice`) and asks again. After it, the same dialog shows the server's
       answer: the impact and what changed, or — when it was blocked — the server's reasons (nothing changed).
       The run is never started from here: the next step / full command opens the pending cards again.
       drawn like the shared ConfirmDialog — a round badge above a large title, the rounded pop surface and wide
       buttons across the dialog (confirm: red ⚠ / Cancel · Rewind, done: green ✓ / Confirm, conflict: Close · View conflict window). -->
  <ModalShell
    :open="dialog !== null"
    :size="conflict ? 'md' : 'sm'"
    surface-class="graph-tm-surface"
    :close-on-escape="!running"
    :aria-label="title"
    @close="emit('close')"
  >
    <template #header="{ titleId }">
      <div class="graph-tm-header" :class="`is-${tone}`">
        <span class="graph-tm-badge" aria-hidden="true" data-test="graph-time-machine-badge" :data-icon="badgeIcon" :data-tone="tone">
          <LineIcon :name="badgeIcon" />
        </span>
        <h2 :id="titleId" class="graph-tm-title" data-test="graph-time-machine-title">{{ title }}</h2>
      </div>
    </template>
    <template #default="{ descriptionId }">
      <div
        v-if="dialog"
        :id="descriptionId"
        class="graph-tm-body"
        data-test="graph-time-machine"
        :data-phase="dialog.phase"
        :data-node-id="dialog.nodeId"
        :aria-busy="running ? 'true' : undefined"
      >
        <template v-if="dialog.phase === 'confirm' || dialog.phase === 'running'">
          <p class="graph-tm-label" data-test="graph-time-machine-start" :data-node-id="dialog.nodeId">{{ titleOf(dialog.nodeId) }}</p>
          <!-- the card and one line only; how the restore works is not the person's to read. -->
          <p class="graph-tm-text">{{ t('gui.designer.center.time_machine.confirm_line') }}</p>
          <p v-if="dialog.notice" class="graph-tm-text is-notice" role="alert" data-test="graph-time-machine-notice" :data-notice="dialog.notice">
            {{ t(`gui.designer.center.time_machine.notice_${dialog.notice}`) }}
          </p>
        </template>
        <template v-else-if="conflict">
          <p class="graph-tm-text is-notice" role="alert" data-test="graph-time-machine-conflict" :data-count="conflictFiles.length">
            {{ t('gui.designer.center.time_machine.conflict_line', { count: conflictFiles.length }) }}
          </p>
          <!-- mockup 4 (2 or more): newest card first — done, the one in the conflict window, the ones waiting -->
          <ol class="graph-tm-progress" data-test="graph-time-machine-progress">
            <li v-for="step in doneSteps" :key="step.key" class="is-done" data-state="done" :data-node-id="step.nodeKey">
              <span class="graph-tm-state">✓ {{ t('gui.designer.center.time_machine.state_done') }}</span>
              <span>{{ step.text }}</span>
            </li>
            <li class="is-conflict" data-state="conflict" :data-node-id="conflict.conflictNodeKey ?? undefined">
              <span class="graph-tm-state">! {{ t('gui.designer.center.time_machine.state_conflict') }}</span>
              <span>{{ t('gui.designer.center.time_machine.progress_conflict', { card: conflictCard }) }}</span>
              <!-- up to 3 files; past that the first 3 and one "N more items" line (the whole list is the conflict window's). -->
              <ul v-if="conflictFiles.length" class="graph-tm-list" data-test="graph-time-machine-conflict-files">
                <li v-for="path in shownConflictFiles" :key="path">{{ path }}</li>
                <li v-if="hiddenConflictFiles > 0" class="is-more" data-test="graph-time-machine-conflict-more" :data-rest="hiddenConflictFiles">
                  {{ t('gui.designer.center.time_machine.conflict_more', { rest: hiddenConflictFiles }) }}
                </li>
              </ul>
            </li>
            <li class="is-waiting" data-state="waiting">
              <span class="graph-tm-state">{{ t('gui.designer.center.time_machine.state_waiting') }}</span>
              <span>{{ t('gui.designer.center.time_machine.progress_rest', { card: conflictCard }) }}</span>
            </li>
            <li v-for="key in conflict.waitingNodeKeys ?? []" :key="key" class="is-waiting" data-state="waiting" :data-node-id="key">
              <span class="graph-tm-state">{{ t('gui.designer.center.time_machine.state_waiting') }}</span>
              <span>{{ t('gui.designer.center.time_machine.progress_card', { card: titleOf(key) }) }}</span>
            </li>
            <li class="is-waiting" data-state="waiting">
              <span class="graph-tm-state">{{ t('gui.designer.center.time_machine.state_waiting') }}</span>
              <span>{{ t('gui.designer.center.time_machine.progress_record') }}</span>
            </li>
          </ol>
          <p class="graph-tm-note">{{ t('gui.designer.center.time_machine.conflict_next') }}</p>
        </template>
        <template v-else-if="done">
          <p class="graph-tm-text" role="status" data-test="graph-time-machine-result">{{ t('gui.designer.center.time_machine.done_line') }}</p>
        </template>
        <template v-else-if="blocked">
          <p class="graph-tm-text" role="alert" data-test="graph-time-machine-reasons">{{ blockedText }}</p>
        </template>
        <p v-else class="graph-tm-text" role="alert" data-test="graph-time-machine-failure">{{ failureText }}</p>
      </div>
    </template>
    <template #footer>
      <div class="graph-tm-actions">
        <template v-if="dialog?.phase === 'confirm' || running">
          <Button variant="secondary" :disabled="running" data-test="graph-time-machine-cancel" @click="emit('close')">
            {{ t('gui.designer.center.time_machine.cancel') }}
          </Button>
          <Button
            variant="danger"
            :loading="running"
            :disabled="dialog?.notice === 'unavailable'"
            data-test="graph-time-machine-confirm"
            @click="emit('confirm')"
          >
            {{ t('gui.designer.center.time_machine.confirm') }}
          </Button>
        </template>
        <template v-else-if="conflict">
          <Button variant="secondary" data-test="graph-time-machine-close" @click="emit('close')">
            {{ t('gui.designer.center.time_machine.dismiss') }}
          </Button>
          <Button
            variant="primary"
            :disabled="conflict.conflictMergeId == null"
            data-test="graph-time-machine-open-conflict"
            @click="openConflict"
          >
            {{ t('gui.designer.center.time_machine.open_conflict') }}
          </Button>
        </template>
        <Button v-else variant="primary" data-test="graph-time-machine-close" @click="emit('close')">
          {{ t('gui.designer.center.time_machine.close') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Input: the session's dialog (designerCenterSession `timeMachine`), the Flow's card titles (node key -> title) and
// card numbers (node key -> canvas cardRef.local, e.g. "#2").
// Output: `confirm` (run it), `close` and `open-conflict` (the parked conflict session's window). Never calls an API itself.
import { computed, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../../components/ui/Button.vue'
import LineIcon, { type LineIconName } from '../../../../components/ui/LineIcon.vue'
import ModalShell from '../../../../components/ui/ModalShell.vue'
import type { FlowTimeMachineDialog } from '../designerCenterSession'

const props = withDefaults(
  defineProps<{
    dialog: DeepReadonly<FlowTimeMachineDialog> | null
    titles: ReadonlyMap<string, string>
    /** each card's number as its canvas head shows it (cardRef.local); a card without one shows its name only. */
    numbers?: ReadonlyMap<string, string>
  }>(),
  { numbers: () => new Map<string, string>() },
)

const emit = defineEmits<{ confirm: []; close: []; 'open-conflict': [mergeId: number] }>()

const { t, te } = useI18n()

/** files past this many are one "N more items" line; the whole list is the conflict window's. */
const CONFLICT_FILES_SHOWN = 3

const running = computed(() => props.dialog?.phase === 'running')
const outcome = computed(() => props.dialog?.outcome ?? null)
const finished = computed(() => (outcome.value?.kind === 'done' ? outcome.value.result : null))
/** files that differ from "after" went to the conflict window; the rest is restored once it is resolved. */
const conflict = computed(() => (finished.value?.operationStatus === 'conflict' ? finished.value : null))
const done = computed(() => (conflict.value ? null : finished.value))
const blocked = computed(() => (outcome.value?.kind === 'blocked' ? outcome.value : null))

const conflictFiles = computed<readonly string[]>(() => conflict.value?.conflictFiles ?? [])
const shownConflictFiles = computed(() => conflictFiles.value.length > CONFLICT_FILES_SHOWN ? conflictFiles.value.slice(0, CONFLICT_FILES_SHOWN) : conflictFiles.value)
const hiddenConflictFiles = computed(() => conflictFiles.value.length - shownConflictFiles.value.length)

/** The header badge (ConfirmDialog's look): green ✓ once rewound, red ⚠ for the confirm, a conflict or a failure. */
const tone = computed<'success' | 'danger'>(() => (done.value ? 'success' : 'danger'))
const badgeIcon = computed<LineIconName>(() => (done.value ? 'check-circle' : 'alert'))

/** each card done so far, newest first, with its revert commit. */
const doneSteps = computed(() => (finished.value?.revertSteps ?? []).map((step, i) => ({
  key: `${step.nodeKey}:${i}`,
  nodeKey: step.nodeKey,
  text: step.outcome === 'empty' || !step.revertCommit
    ? t('gui.designer.center.time_machine.progress_empty', { card: titleOf(step.nodeKey) })
    : t('gui.designer.center.time_machine.progress_done', { card: titleOf(step.nodeKey), commit: step.revertCommit.slice(0, 7) }),
})))
const conflictCard = computed(() => titleOf(conflict.value?.conflictNodeKey || props.dialog?.nodeId || ''))

/** [충돌 창 보기]: the container opens the Git panel on the parked session. */
function openConflict(): void {
  const mergeId = conflict.value?.conflictMergeId
  if (typeof mergeId === 'number') emit('open-conflict', mergeId)
}

const title = computed(() => {
  const phase = props.dialog?.phase ?? 'confirm'
  if (conflict.value) return t('gui.designer.center.time_machine.title_conflict')
  return t(`gui.designer.center.time_machine.title_${phase === 'running' ? 'confirm' : phase}`)
})

/**
 * a card as its canvas head names it — "실행 #2" (title + number), the title alone without a number. The
 * internal node key (gn_…) is never shown: a card the shown Graph does not have reads as its number, else "노드".
 */
function titleOf(nodeId: string): string {
  const name = props.titles.get(nodeId)?.trim() ?? ''
  const number = props.numbers.get(nodeId)?.trim() ?? ''
  if (name && number) return `${name} ${number}`
  return name || number || t('gui.designer.center.node_kinds.unknown')
}

/** Blocked: the server's first reason, in its own words (the details stay in the server's records). */
const blockedText = computed(() => {
  const first = blocked.value?.reasons[0]
  return first?.message || first?.code || t('gui.designer.center.time_machine.failed')
})

/** Not run: the server's own message (x-locale), else the code's sentence, else the common one. */
const failureText = computed(() => {
  const ended = outcome.value
  if (!ended || ended.kind === 'skipped') return t('gui.designer.center.time_machine.skipped')
  if (ended.kind !== 'failed') return ''
  if (ended.message && ended.message !== ended.code) return ended.message
  const key = ended.code ? `gui.designer.top.run_errors.${ended.code}` : ''
  return key && te(key) ? t(key) : t('gui.designer.center.time_machine.failed')
})
</script>

<style scoped>
/* the shared ConfirmDialog's surface (theme.css pop surface / radius / shadow). */
:global(.ui-modal-surface.graph-tm-surface) {
  background: var(--fg2-pop-surface);
  border-radius: var(--fg2-pop-radius);
  box-shadow: var(--fg2-pop-shadow);
}

:global(.ui-modal-surface.ui-modal-surface--sm.graph-tm-surface) {
  max-width: 420px;
}

.graph-tm-header {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 14px;
  padding: 24px 24px 0;
}

.graph-tm-badge {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: rgba(255, 100, 120, 0.14);
  color: #ff8c9c;
}

.graph-tm-badge :deep(svg) {
  width: 22px;
  height: 22px;
}

.graph-tm-header.is-success .graph-tm-badge {
  background: var(--fg2-status-success-bg);
  color: var(--fg2-status-success-fg);
}

.graph-tm-title {
  margin: 0;
  color: var(--fg2-text);
  font-size: 18px;
  font-weight: 700;
}

.graph-tm-body {
  padding: 10px 0 14px;
  color: var(--fg2-text-2, var(--fg2-text));
  font-size: 14px;
  line-height: 1.55;
}

.graph-tm-text,
.graph-tm-label,
.graph-tm-note {
  margin: 0 0 8px;
}

.graph-tm-label {
  color: var(--fg2-text);
  font-weight: 650;
}

.graph-tm-note {
  color: var(--fg2-muted);
  font-size: 13px;
}

.graph-tm-list {
  margin: 0 0 10px;
  padding-left: 20px;
}

.graph-tm-list > li.is-more {
  list-style: none;
  margin-left: -20px;
  color: var(--fg2-muted);
}

.graph-tm-list.is-reasons,
.graph-tm-text.is-notice {
  color: var(--fg2-status-danger-fg);
}

.graph-tm-progress {
  margin: 0 0 10px;
  padding: 0;
  list-style: none;
  font-size: 13px;
}

.graph-tm-progress > li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
  padding: 6px 0;
  border-bottom: 1px solid var(--fg2-border, transparent);
}

.graph-tm-progress > li > .graph-tm-list {
  flex-basis: 100%;
  margin: 2px 0;
}

.graph-tm-state {
  min-width: 48px;
  font-weight: 650;
}

.graph-tm-progress > li.is-done .graph-tm-state {
  color: var(--fg2-status-success-fg, inherit);
}

.graph-tm-progress > li.is-conflict .graph-tm-state {
  color: var(--fg2-status-danger-fg);
}

.graph-tm-progress > li.is-waiting {
  color: var(--fg2-muted);
}

/* Equal, taller buttons across the dialog's width (ConfirmDialog's footer). */
.graph-tm-actions {
  display: flex;
  gap: 10px;
  padding: 8px 24px 24px;
}

.graph-tm-actions > :deep(.ui-btn) {
  flex: 1;
  height: 40px;
  border-radius: var(--fg2-inset-radius);
}

/* FlowGate theme (theme.css). */
:where(:root[data-flowgate-theme]) .graph-tm-badge { background: var(--fg2-status-danger-bg); color: var(--fg2-status-danger-fg); }
:where(:root[data-flowgate-theme]) .graph-tm-title { font-size: 16px; }
:where(:root[data-flowgate-theme]) .graph-tm-body { font-size: 13px; }
</style>
