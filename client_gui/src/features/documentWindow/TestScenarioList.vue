<template>
  <!-- the scenario list — the one view of a test card's cases with their 실시 (execution) and 결과 (the review's
       judgement). The inspector's scenario window and the document window's scenario / report bodies draw this component.
       The summary line is the results (pass · fail · not run, and waiting for review when there are any); executions to
       run again · broken · skipped follow it only when there are any. A case to run again or waiting for review is never told
       or counted as not run.
       While the 결과 are not the shown cases' (`reviews` loading / error) no 결과 is shown or counted: "–", why in the tooltip. -->
  <div class="tsl" data-test="test-scenario-list" :data-reviews="reviews">
    <div class="tsl-tally" data-test="test-scenario-tally">
      <span class="tsl-count">{{ t(k('count'), { n: total }) }}</span>
      <span v-for="word in REVIEW_RESULTS" :key="word" class="tsl-result" :class="`tsl-result--${word}`" :title="reviewsKnown ? undefined : reviewsTip" :data-test="`test-scenario-tally-${word}`">{{ t(k(`result_${word}`)) }} {{ reviewsKnown ? tally[word] : '–' }}</span>
      <span v-if="reviewsKnown && tally.waiting" class="tsl-result tsl-result--waiting" data-test="test-scenario-tally-waiting">{{ t(k('result_waiting')) }} {{ tally.waiting }}</span>
      <template v-if="tally.rerun || tally.broken || tally.skipped">
        <span class="tsl-sep" aria-hidden="true">·</span>
        <span v-if="tally.rerun" class="tsl-result tsl-result--rerun" data-test="test-scenario-tally-rerun">{{ t(k('execution_rerun')) }} {{ tally.rerun }}</span>
        <span v-if="tally.broken" class="tsl-result tsl-result--broken" data-test="test-scenario-tally-broken">{{ t(k('execution_broken')) }} {{ tally.broken }}</span>
        <span v-if="tally.skipped" class="tsl-result tsl-result--skipped" data-test="test-scenario-tally-skipped">{{ t(k('execution_skipped')) }} {{ tally.skipped }}</span>
      </template>
    </div>
    <div class="tsl-scroll">
      <table>
        <thead><tr>
          <th>{{ t(k('id')) }}</th><th>{{ t(k('title')) }}</th><th class="tsl-c">{{ t(k('execution')) }}</th><th class="tsl-c">{{ t(k('result')) }}</th><th class="tsl-c">{{ t(k('attachments')) }}</th><th v-if="interactive" />
        </tr></thead>
        <tbody>
          <tr v-if="!rows.length"><td :colspan="interactive ? 6 : 5" class="tsl-empty" data-test="test-scenario-empty">{{ t(k('empty')) }}</td></tr>
          <!-- one click on the title (or anywhere on the row) opens the case window; ✎ stays as it was. -->
          <tr v-for="row in sortedRows" :key="row.caseId" data-test="test-scenario-row" :data-case="row.caseId" :data-result="row.result" :data-execution="executionWord(row)" :data-review="reviewsKnown ? reviewWord(row) : 'unknown'" :class="{ 'tsl-row--open': interactive }" @click="interactive && emit('open', row.caseId)">
            <td class="tsl-id">{{ row.caseId }}</td>
            <td class="tsl-title"><button v-if="interactive" type="button" class="tsl-title-open" data-test="test-scenario-title" @click.stop="emit('open', row.caseId)">{{ row.title }}</button><template v-else>{{ row.title }}</template><span v-if="timeoutLabels?.[row.caseId]" class="tsl-timeout" :title="timeoutLabels[row.caseId]" data-test="test-scenario-timeout">⏱ {{ timeoutLabels[row.caseId] }}</span></td>
            <td class="tsl-c"><span class="tsl-result" :class="`tsl-result--${pending.has(row.caseId) ? 'running' : executionWord(row)}`" :title="executionTip(row) || undefined" data-test="test-scenario-execution">{{ pending.has(row.caseId) ? t(k('result_running')) : t(k(`execution_${executionWord(row)}`)) }}<template v-if="rerunOf(row)"> ({{ t(k(`rerun_${rerunOf(row)}`)) }})</template></span></td>
            <td class="tsl-c"><span v-if="reviewsKnown" class="tsl-result" :class="`tsl-result--${reviewWord(row)}`" data-test="test-scenario-result">{{ t(k(`result_${reviewWord(row)}`)) }}</span><span v-else class="tsl-result tsl-result--unknown" :title="reviewsTip" data-test="test-scenario-result">–</span></td>
            <!-- 첨부 = the case's evidence files; in a window that opens cases, 📎 is a button that opens its evidence windows. -->
            <td class="tsl-c tsl-evidence"><template v-if="row.evidence.total"><button v-if="interactive" type="button" class="tsl-clip" :title="t(k('evidence_tip'), { n: row.evidence.total })" data-test="test-scenario-evidence" @click.stop="emit('evidence', row.caseId)">📎 {{ row.evidence.total }}</button><span v-else :title="t(k('evidence_tip'), { n: row.evidence.total })" data-test="test-scenario-evidence">📎{{ row.evidence.total }}</span></template></td>
            <td v-if="interactive" class="tsl-open"><button type="button" class="tsl-edit" :aria-label="t(k('open'), { id: row.caseId })" :title="t(k('open'), { id: row.caseId })" data-test="test-scenario-open" @click.stop="emit('open', row.caseId)">✎</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <section v-if="overallComment" class="tsl-comment" data-test="test-scenario-comment">
      <h4>{{ t(k('comment')) }}</h4>
      <p>{{ overallComment }}</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { testSpecExecutionOf, type TestCaseExecution, type TestCaseReviewResult, type TestCaseReviewsState, type TestScenarioCounts, type TestScenarioRow } from '@/features/document'

const props = withDefaults(defineProps<{
  rows: readonly TestScenarioRow[]
  /** The tally of the recorded results; only its total is read (the summary line counts 결과 and 실시 from the rows). */
  counts?: TestScenarioCounts | null
  /** The AI's few lines over the run (the report); nothing is drawn without it. */
  overallComment?: string | null
  /** Case ids a live run has not reported yet. */
  pendingCaseIds?: readonly string[]
  /** A case can be opened (the inspector); the document window only reads. */
  interactive?: boolean
  /** code case id -> its time limit as words ("2 min"), drawn beside the title so it shows without opening the case. */
  timeoutLabels?: Readonly<Record<string, string>> | null
  /** Whether the rows' 결과 are the shown cases' (the case reviews read for them): `loading` / `error` shows none. */
  reviews?: TestCaseReviewsState
}>(), { counts: null, overallComment: null, pendingCaseIds: () => [], interactive: false, timeoutLabels: null, reviews: 'ready' })
const emit = defineEmits<{ open: [caseId: string]; evidence: [caseId: string] }>()

const { t } = useI18n()
const k = (key: string) => `gui.document_window.test.scenario.${key}`
const REVIEW_RESULTS: readonly TestCaseReviewResult[] = ['pass', 'fail', 'not_run']
const pending = computed(() => new Set(props.pendingCaseIds))
// the list is drawn in case-id order, not in the order the scenario document lists its cases (an AI that
// rewrites a scenario may slot a new TC-038 next to TC-018). Numbers compare as numbers (TC-2 before TC-10) and ids
// with the same prefix stay together; equal ids keep the document order. The document itself and the run order are
// left as they are.
const caseIdOrder = new Intl.Collator(undefined, { numeric: true })
const sortedRows = computed(() => [...props.rows].sort((a, b) => caseIdOrder.compare(a.caseId, b.caseId)))
/** 실시 of a row: as given, else read from its recorded result (the server's rule). */
const executionOf = (row: TestScenarioRow): TestCaseExecution => row.execution ?? testSpecExecutionOf(row.result, row.skipReason)
/** 결과 of a row: the review's judgement, not run without one. */
const reviewOf = (row: TestScenarioRow): TestCaseReviewResult => row.reviewResult ?? 'not_run'
/** Why the case has to run again; null while a run of it is going. */
const rerunOf = (row: TestScenarioRow) => (pending.value.has(row.caseId) ? null : row.rerunReason ?? null)
const executionWord = (row: TestScenarioRow): TestCaseExecution | 'rerun' => (rerunOf(row) ? 'rerun' : executionOf(row))
const reviewWord = (row: TestScenarioRow): TestCaseReviewResult | 'waiting' => (row.reviewWaiting ? 'waiting' : reviewOf(row))
const total = computed(() => props.counts?.total ?? props.rows.length)
const reviewsKnown = computed(() => props.reviews === 'ready')
const reviewsTip = computed(() => t(k(props.reviews === 'error' ? 'reviews_error' : 'reviews_loading')))
/** The summary line: results pass · fail · not run · waiting, and executions to run again · broken · skipped (the last four only when there are any). */
const tally = computed(() => {
  const out = { pass: 0, fail: 0, not_run: 0, waiting: 0, rerun: 0, broken: 0, skipped: 0 }
  for (const row of props.rows) {
    out[reviewWord(row)]++
    const execution = executionWord(row)
    if (execution === 'rerun' || execution === 'broken' || execution === 'skipped') out[execution]++
  }
  return out
})
/** Who recorded the 실시 and, for a skipped case, why. */
function executionTip(row: TestScenarioRow): string {
  return [row.resultBy?.name, executionOf(row) === 'skipped' ? row.skipReason : null].filter(Boolean).join(' · ')
}
</script>

<style scoped>
.tsl { display: flex; flex-direction: column; gap: 10px; min-width: 0; color: var(--fg2-text); font-size: 12px; }
.tsl-tally { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.tsl-count { color: var(--fg2-muted); margin-right: 4px; }
.tsl-sep { color: var(--fg2-muted); }
.tsl-scroll { overflow: auto; min-width: 0; }
table { width: 100%; border-collapse: collapse; }
/* a column title stays on one line. The title column takes the spare width (width: 100%), so a column whose
   cells are all empty shrank to its title's narrowest width and broke it letter by letter. */
th { text-align: left; color: var(--fg2-muted); font-weight: normal; white-space: nowrap; }
th, td { padding: 8px; border-bottom: 1px solid var(--fg2-line); vertical-align: middle; }
th.tsl-c, td.tsl-c { text-align: center; white-space: nowrap; }
.tsl-id { color: var(--fg2-muted); white-space: nowrap; }
.tsl-title { min-width: 180px; width: 100%; }
.tsl-timeout { margin-left: 8px; color: var(--fg2-muted); font-size: 11px; white-space: nowrap; }
.tsl-row--open { cursor: pointer; }
.tsl-row--open:hover td { background: rgba(91, 156, 245, 0.08); }
.tsl-title-open { padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.tsl-row--open:hover .tsl-title-open, .tsl-title-open:focus-visible { color: var(--fg2-status-info-fg, #5b9cf5); text-decoration: underline; }
.tsl-result { display: inline-block; padding: 1px 8px; border: 1px solid var(--fg2-line-strong); border-radius: 999px; white-space: nowrap; color: var(--fg2-muted); }
.tsl-result--pass { border-color: var(--fg2-status-success-fg, #3fb27f); color: var(--fg2-status-success-fg, #3fb27f); }
.tsl-result--done { border-color: var(--fg2-status-info-fg, #5b9cf5); color: var(--fg2-status-info-fg, #5b9cf5); }
.tsl-result--fail, .tsl-result--broken { border-color: var(--fg2-status-danger-fg, #e5677a); color: var(--fg2-status-danger-fg, #e5677a); }
.tsl-result--skipped, .tsl-result--rerun, .tsl-result--waiting { border-color: var(--fg2-yellow, #d9a441); color: var(--fg2-yellow, #d9a441); }
.tsl-result--running { border-color: var(--fg2-status-info-fg, #5b9cf5); color: var(--fg2-status-info-fg, #5b9cf5); }
.tsl-evidence, .tsl-open { white-space: nowrap; }
.tsl-edit { padding: 2px 6px; border: 0; border-radius: 6px; background: none; color: var(--fg2-muted); font: inherit; cursor: pointer; }
.tsl-edit:hover { color: var(--fg2-text); background: var(--fg2-line); }
.tsl-evidence { color: var(--fg2-muted); }
.tsl-clip { padding: 0; border: 0; border-bottom: 1px dashed #3b5f99; background: none; color: var(--fg2-status-info-fg, #5b9cf5); font: inherit; cursor: pointer; }
.tsl-empty { color: var(--fg2-muted); text-align: center; }
.tsl-comment { padding: 10px 12px; border: 1px solid var(--fg2-line); border-radius: 8px; }
.tsl-comment h4 { margin: 0 0 6px; color: var(--fg2-muted); font-size: 11.5px; font-weight: normal; }
.tsl-comment p { margin: 0; white-space: pre-wrap; }
</style>
