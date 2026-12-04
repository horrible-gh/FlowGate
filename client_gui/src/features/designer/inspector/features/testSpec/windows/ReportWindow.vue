<template>
  <!-- F81: the report is the scenario list again — the recorded results tallied, and the AI's few lines under it.
       The same component the scenario window and the document window draw (TestScenarioList). -->
  <ModelessShell kind-color="#f0a23a" v-if="card && state" ref="shell" :open="state.open" :minimized="state.minimized" :title="t(k('title'))"
    :initial-x="geometry('x', 130)" :initial-y="geometry('y', 100)" :initial-width="geometry('width', 860)" :initial-height="geometry('height', 600)"
    :close-on-escape="false" @update:minimized="state.minimized = $event" @close="close">
    <template #header>{{ t(k('title')) }}</template>
    <div class="report" data-test="report-window">
      <InspectorPaneState v-if="card.test.status.value === 'error'" state="error" retryable @retry="card.reload()" />
      <TestScenarioList :rows="card.scenarioRows.value" :pending-case-ids="pending" interactive
        @open="card.openWindow('case', $event)" @remarks="card.openWindow('remark', $event)" />
      <section class="report-comment" data-test="report-comment">
        <label :for="commentId">{{ t(k('comment')) }}</label>
        <textarea :id="commentId" v-model="comment" rows="3" data-test="report-comment-input" />
        <div class="report-comment-actions">
          <span v-if="commentFailed" class="report-comment-failed" role="alert" data-test="report-comment-failed">{{ t(k('comment_failed')) }}</span>
          <button type="button" :disabled="!commentReady" data-test="report-comment-save" @click="saveComment">{{ t(k('comment_save')) }}</button>
        </div>
      </section>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { testSpecOverallCommentSave } from '@/features/document'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { TestScenarioList } from '@/features/documentWindow'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { useScenarioWindow } from './scenarioWindowModel'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.report.${key}`
const { card, shell, state, close, geometry } = useScenarioWindow(() => props.target, 'report')
/** F81-23: the one comment a person or the AI writes on the report; saved through the result entry. */
const commentId = `report-comment-${Math.random().toString(36).slice(2)}`
const savedComment = computed(() => card.value?.view.value?.scenario?.overallComment ?? '')
const comment = ref(savedComment.value)
const commentSaving = ref(false)
const commentFailed = ref(false)
watch(savedComment, (value) => { if (!commentSaving.value) comment.value = value })
const tsDocId = computed(() => card.value?.view.value?.tsDocId ?? null)
const commentReady = computed(() => !!tsDocId.value && !commentSaving.value && comment.value.trim() !== savedComment.value.trim() && comment.value.trim().length > 0)
async function saveComment() {
  if (!commentReady.value || !tsDocId.value) return
  commentSaving.value = true
  commentFailed.value = false
  try {
    await testSpecOverallCommentSave(tsDocId.value, comment.value.trim())
    await card.value?.reload()
  } catch {
    commentFailed.value = true
  } finally {
    commentSaving.value = false
  }
}
/** Cases the live run has selected and not reported yet. */
const pending = computed(() => {
  const run = card.value?.view.value?.activeRun
  return run && card.value?.test.runState.value.active ? [...(run.selectedCaseIds ?? [])] : []
})
</script>
<style scoped>
.report { color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
.report-comment { display: flex; flex-direction: column; gap: 6px; margin-top: 12px; }
.report-comment textarea { width: 100%; box-sizing: border-box; resize: vertical; font: inherit; }
.report-comment-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; }
.report-comment-failed { color: var(--fg2-status-danger-fg); }
</style>
