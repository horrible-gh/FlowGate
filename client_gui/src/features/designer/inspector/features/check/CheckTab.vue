<template>
  <!-- the check section of the documents tab (row): the AC's check
       state and the Flow's Git reflection state (status, branch, ahead / behind, merge commit, a final
       approval Git finished without its approval, the final approval job still running), with
       "Git Open panel" (Host intent `show-tool: git`) for Git in detail and ↗ Open for the AC in its document window (✎ in its editor).
       The final approval itself is the header action (CheckAction). A thin container: useCheck reads,
       checkModel decides the wording.
       the v7 check card (0035 cmid.* / cend.*): the single check-result line
       (check state pill · Git state and branch as its summary · "Git 패널 열기 ↗" · ↗), built from the
       common slot list part; the Git notes and the running-job line stay below. -->
  <section class="inspector-check" data-test="inspector-check" :data-review="reviewStatus ?? ''" :data-git="git?.status ?? ''">
    <InspectorSlotList :edit-refusal="refusals.update.value" :write-refusal="refusals.update.value ?? refusals.create.value" :slots="lines" :editable="!target.readOnly" @open="open" @nav="openGit" @edit="edit" @history="history">
      <!-- a document line's [업로드][다운로드]. -->
      <template #io="{ docId }"><DocumentIoGroup :doc-id="docId"  :project-id="target.projectId" :group-id="target.flowId" :card="cardDocumentContext(target, docId)" /></template>
      <template #summary>
        <span v-if="gitLine" class="inspector-check-git" data-test="check-git" :data-status="gitLine.status" :data-tone="gitLine.tone">{{ t(k(gitLine.key), { status: gitLine.status }) }}</span>
        <span v-if="git?.branch && git.status !== 'none'" class="inspector-check-sub" data-test="check-git-branch">{{ t(k('git.branch'), { branch: git.branch }) }}</span>
      </template>
    </InspectorSlotList>

    <details v-if="(gitStatus === 'loading' && !git) || gitErrorKey || notes.length || jobLine" :key="target.docId ?? undefined" class="inspector-check-details" data-test="check-details">
      <summary>{{ t('gui.designer.inspector.pane.details') }}</summary>
    <InspectorPaneState v-if="gitStatus === 'loading' && !git" state="loading" />
    <div v-if="gitErrorKey" data-test="check-git-error">
      <InspectorReason :text="t(k(gitErrorKey))" tone="warning" />
    </div>
    <p v-for="note in notes" :key="note.key" class="inspector-check-sub" data-test="check-git-note" :data-key="note.key">{{ t(k(note.key), { ...note.params }) }}</p>
    <div v-if="jobLine" data-test="check-job">
      <InspectorReason :text="t(k(jobLine.key), { ...jobLine.params })" tone="warning" />
    </div>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import InspectorPaneState from '../../../../../components/inspector/InspectorPaneState.vue'
import InspectorReason from '../../../../../components/inspector/InspectorReason.vue'
import InspectorSlotList, { type InspectorSlotView } from '../../parts/InspectorSlotList.vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { cardDocumentContext, DocumentIoGroup, openDocument, openDocumentHistory, useDocumentRefusals } from '../../openDocument'
import { checkGitLine, checkGitNotes, checkJobLine, checkReviewKey, checkReviewTone } from './checkModel'
import { useCheck } from './useCheck'

const props = defineProps<{
  target: InspectorTarget
}>()

const { t } = useI18n()
// The server's refusals of editing the card's documents: ✎ and the row actions go off with the reason as their tooltip.
const refusals = useDocumentRefusals()

const k = (key: string) => `gui.inspector.check.${key}`

const { reviewStatus, git, gitStatus, gitErrorKey, availability, openGit, open } = useCheck(() => props.target)

const reviewKey = computed(() => checkReviewKey(reviewStatus.value))
const gitLine = computed(() => (git.value ? checkGitLine(git.value.status) : null))
const notes = computed(() => (git.value ? checkGitNotes(git.value) : []))
const jobLine = computed(() => checkJobLine(git.value, props.target.docId))

/** The one v7 line: the check state as the pill; the Git state and branch are rendered as the summary above. */
const lines = computed<InspectorSlotView[]>(() => {
  const tone = checkReviewTone(reviewStatus.value)
  return [
    {
      key: 'result',
      kind: 'result',
      name: t(k('slot.result')),
      id: props.target.docId,
      state: { label: t(k(reviewKey.value), { status: reviewStatus.value ?? '' }), tone },
      focus: tone === 'warning',
      danger: tone === 'danger' || gitLine.value?.tone === 'danger',
      nav: availability.value.openGit.visible ? { label: t(k('open_git')), title: t(k('open_git_hint')) } : null,
      open: availability.value.open.visible ? 'enabled' : 'none',
      testIds: { state: 'check-review', nav: 'check-open-git', open: 'check-open' },
    },
  ]
})

/** ✎: the AC's document window, straight in its editor. */
function edit(line: InspectorSlotView) {
  if (line.id) openDocument(line.id, 'edit', { card: cardDocumentContext(props.target, line.id) })
}

/** The history button: the document's review·rejection history window. */
function history(line: InspectorSlotView) {
  if (line.id) openDocumentHistory(line.id)
}
</script>

<style scoped>
.inspector-check {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--fg2-border, transparent);
}

.inspector-check-git {
  overflow: hidden;
  color: var(--fg2-theme-muted, #9cb1c7);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  text-overflow: ellipsis;
}

.inspector-check-git[data-tone='warning'] {
  color: var(--fg2-status-warning-fg);
}

.inspector-check-git[data-tone='danger'] {
  color: var(--fg2-status-danger-fg);
}

.inspector-check-git[data-tone='success'] {
  color: var(--fg2-status-success-fg, inherit);
}

.inspector-check-sub {
  margin: 0;
  overflow: hidden;
  color: var(--fg2-muted);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  text-overflow: ellipsis;
}
</style>
