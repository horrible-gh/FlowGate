<template>
  <!-- the report is not the scenario list again (that stays in the scenario window). It is the tally in one
       line, one line per failed / skipped case (a passed case is only counted) and the overall comment. -->
  <ModelessShell kind-color="#f0a23a" v-if="card && state" ref="shell" :open="state.open" :minimized="state.minimized" :title="t(k('title'))"
    :initial-x="geometry('x', 130)" :initial-y="geometry('y', 100)" :initial-width="geometry('width', 860)" :initial-height="geometry('height', 600)"
    :close-on-escape="false" @update:minimized="state.minimized = $event" @close="close">
    <template #header>{{ t(k('title')) }}</template>
    <div class="report" data-test="report-window">
      <InspectorPaneState v-if="card.test.status.value === 'error'" state="error" retryable @retry="card.reload()" />
      <div class="report-tally" data-test="report-tally">
        <span v-for="word in TALLY" :key="word" class="report-result" :class="`report-result--${word}`" :data-test="`report-tally-${word}`">{{ t(s(`result_${word}`)) }} {{ tally[word] }}</span>
        <!-- The record shown was made through a chat: say so, with the person who called the chat. -->
        <span v-if="recordChatBy" class="report-chat-by" data-test="report-chat-by">{{ t(k('chat_by'), { name: recordChatBy }) }}</span>
      </div>
      <table v-if="shownRows.length" class="report-cases" data-test="report-cases">
        <thead><tr><th>{{ t(s('id')) }}</th><th>{{ t(s('title')) }}</th><th>{{ t(s('result')) }}</th><th /></tr></thead>
        <tbody>
          <!-- the same click as the scenario list — the title (or the row) opens the case window. -->
          <tr v-for="row in shownRows" :key="row.caseId" class="report-case" data-test="report-case" :data-case="row.caseId" :data-result="row.result" @click="openCase(row.caseId)">
            <td class="report-id">{{ row.caseId }}</td>
            <td class="report-title"><button type="button" class="report-title-open" data-test="report-case-title" @click.stop="openCase(row.caseId)">{{ row.title }}</button></td>
            <td><span class="report-result" :class="`report-result--${pending.includes(row.caseId) ? 'running' : row.result}`" :title="resultTip(row)" data-test="report-case-result">{{ pending.includes(row.caseId) ? t(s('result_running')) : t(s(`result_${row.result}`)) }}</span>
              <span v-if="row.stale && !pending.includes(row.caseId)" class="report-stale" data-test="report-case-stale">{{ t(k('tag_previous_stale')) }}</span></td>
            <td class="report-evidence"><button v-if="row.evidence.total" type="button" class="report-clip" :title="t(s('evidence_tip'), { n: row.evidence.total })" data-test="report-case-evidence" @click.stop="openEvidence(row.caseId)">📎 {{ row.evidence.total }}</button></td>
          </tr>
        </tbody>
      </table>
      <!-- the app's Textarea / Button; who wrote it and when on the left; revert and save only with a change. -->
      <section class="report-comment" data-test="report-comment">
        <label :for="commentId">{{ t(k('comment')) }}</label>
        <Textarea :id="commentId" v-model="comment" :rows="4" data-test="report-comment-input" />
        <div class="report-comment-actions">
          <span v-if="commentBy" class="report-comment-by" data-test="report-comment-by">{{ commentBy }}</span>
          <span v-if="commentFailed" class="report-comment-failed" role="alert" data-test="report-comment-failed">{{ t(k('comment_failed')) }}</span>
          <Button size="sm" variant="ghost" :disabled="!commentChanged || commentSaving" data-test="report-comment-revert" @click="revertComment">{{ t(k('comment_revert')) }}</Button>
          <Button size="sm" variant="primary" :disabled="!commentReady" :loading="commentSaving" data-test="report-comment-save" @click="saveComment">{{ t(k('comment_save')) }}</Button>
        </div>
      </section>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { testSpecOverallCommentSave, type TestCaseResult, type TestScenarioRow } from '@/features/document'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import Textarea from '@/components/ui/Textarea.vue'
import { documentHistoryWhen } from '@/features/documentWindow'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { useScenarioWindow } from './scenarioWindowModel'
import { reportCommentBy, reportRows, reportTally } from './reportWindowModel'
const props = defineProps<{ target: InspectorTarget }>()
const { t } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.report.${key}`
/** The scenario list's words (result names, column titles): the report uses the same ones. */
const s = (key: string) => `gui.document_window.test.scenario.${key}`
const { card, shell, state, close, geometry } = useScenarioWindow(() => props.target, 'report')
/** Pass · Fail · Not run · Skip, in this order. */
const TALLY: readonly TestCaseResult[] = ['pass', 'fail', 'not_run', 'skip']
const rows = computed(() => card.value?.scenarioRows.value ?? [])
const tally = computed(() => reportTally(rows.value))
const shownRows = computed(() => reportRows(rows.value))
function openCase(caseId: string) { card.value?.openWindow('case', caseId) }
/** 📎 opens the case window and, once read, the case's evidence windows. */
function openEvidence(caseId: string) { card.value?.openWindow('case', caseId, { evidence: true }) }
/** Who recorded the result and, for a skip, why. */
function resultTip(row: TestScenarioRow): string {
  return [row.resultBy?.name, row.result === 'skip' ? row.skipReason : null].filter(Boolean).join(' · ')
}
/** the one comment a person or the AI writes on the report; saved through the result entry. */
const commentId = `report-comment-${Math.random().toString(36).slice(2)}`
const savedComment = computed(() => card.value?.view.value?.scenario?.overallComment ?? '')
const comment = ref(savedComment.value)
const commentSaving = ref(false)
const commentFailed = ref(false)
watch(savedComment, (value) => { if (!commentSaving.value) comment.value = value })
const tsDocId = computed(() => card.value?.view.value?.tsDocId ?? null)
const commentChanged = computed(() => comment.value.trim() !== savedComment.value.trim())
const commentReady = computed(() => !!tsDocId.value && !commentSaving.value && commentChanged.value && comment.value.trim().length > 0)
/** the comment's own writer and time as the server recorded them with it. */
const commentBy = computed(() => {
  const by = savedComment.value.trim() ? reportCommentBy(card.value?.view.value?.scenario?.overallCommentBy) : null
  if (!by) return ''
  const who = by.chat ? t(k('chat_by'), { name: by.who }) : by.who
  return by.at ? t(k('comment_by'), { who, at: documentHistoryWhen(by.at) }) : who
})
/** The caller's name when the record the report shows was made through a chat. */
const recordChatBy = computed(() => card.value?.view.value?.latest?.chatCaller?.name || '')
function revertComment() { comment.value = savedComment.value; commentFailed.value = false }
async function saveComment() {
  const docId = tsDocId.value
  if (!commentReady.value || !docId) return
  commentSaving.value = true
  commentFailed.value = false
  try {
    // Not saved unless the Flow's archive answer is "open" (waited for while it is read again).
    const allowed = card.value?.mayWrite() ?? false
    if (allowed !== true && !(await allowed)) {
      commentFailed.value = true
      return
    }
    await testSpecOverallCommentSave(docId, comment.value.trim())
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
.report { display: flex; flex-direction: column; gap: 12px; color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
.report-tally { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.report-chat-by { color: var(--fg2-muted); font-size: 12px; }
.report-result { display: inline-block; padding: 1px 8px; border: 1px solid var(--fg2-status-info-fg, #5b9cf5); border-radius: 999px; white-space: nowrap; color: var(--fg2-status-info-fg, #5b9cf5); font-size: 12px; }
.report-result--pass { border-color: var(--fg2-status-success-fg, #3fb27f); color: var(--fg2-status-success-fg, #3fb27f); }
.report-result--fail { border-color: var(--fg2-status-danger-fg, #e5677a); color: var(--fg2-status-danger-fg, #e5677a); }
.report-stale { margin-left: 6px; color: var(--fg2-muted); font-size: 11px; white-space: nowrap; }
.report-cases { width: 100%; border-collapse: collapse; font-size: 12px; }
.report-cases th { text-align: left; color: var(--fg2-muted); font-weight: normal; white-space: nowrap; }
.report-cases th, .report-cases td { padding: 8px; border-bottom: 1px solid var(--fg2-line); vertical-align: middle; }
.report-case { cursor: pointer; }
.report-case:hover td { background: var(--fg2-hover, rgba(91, 156, 245, 0.08)); }
.report-id, .report-evidence { color: var(--fg2-muted); white-space: nowrap; }
.report-title { width: 100%; }
.report-title-open { padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.report-case:hover .report-title-open, .report-title-open:focus-visible { color: var(--fg2-status-info-fg, #5b9cf5); text-decoration: underline; }
.report-clip { padding: 0; border: 0; border-bottom: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-info-line, #3b5f99); background: none; color: var(--fg2-status-info-fg, #5b9cf5); font: inherit; cursor: pointer; }
.report-comment { display: flex; flex-direction: column; gap: 6px; }
.report-comment label { font-weight: 600; }
.report-comment-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; }
.report-comment-by { margin-right: auto; color: var(--fg2-muted); font-size: var(--fg2-theme-fs-sub, 11.5px); }
.report-comment-failed { color: var(--fg2-status-danger-fg); }
</style>
