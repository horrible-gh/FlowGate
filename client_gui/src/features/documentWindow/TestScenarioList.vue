<template>
  <!-- the scenario list — the one view of a test card's cases with their 실시 (execution) and 결과 (the review's
       judgement). The inspector's scenario window and the document window's scenario / report bodies draw this component.
       The summary line counts the 결과 (pass · fail); a case without one counts as 실시 when it ran and as 미실시 when both
       its columns are not run, each shown only when there is one. A case carried out again after a fail is counted apart
       from the other 실시 until it has a 결과; in the list it reads as 실시, in its color. Broken · skipped 실시 follow, only
       when there are any.
       A pass after a fix is counted apart from the other passes, only when there is one; in the list it reads as a pass, in its color.
       While the 결과 are not the shown cases' (`reviews` loading / error) no 결과 is shown or counted: "–", why in the tooltip. -->
  <div class="tsl" data-test="test-scenario-list" :data-reviews="reviews">
    <div class="tsl-tally" data-test="test-scenario-tally">
      <span class="tsl-count">{{ t(k('count'), { n: total }) }}</span>
      <span v-for="word in tallyWords" :key="word" class="tsl-result" :class="`tsl-result--${word}`" :title="reviewsKnown ? undefined : reviewsTip" :data-test="`test-scenario-tally-${word}`">{{ t(k(word === 'done' || word === 'retested' ? `execution_${word}` : `result_${word}`)) }} {{ reviewsKnown ? tally[word] : '–' }}</span>
      <template v-if="tally.broken || tally.skipped">
        <span class="tsl-sep" aria-hidden="true">·</span>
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
          <tr v-for="row in sortedRows" :key="row.caseId" data-test="test-scenario-row" :data-case="row.caseId" :data-result="row.result" :data-execution="executionOf(row)" :data-review="reviewsKnown ? reviewOf(row) : 'unknown'" :class="{ 'tsl-row--open': interactive }" @click="interactive && emit('open', row.caseId)">
            <td class="tsl-id">{{ row.caseId }}</td>
            <td class="tsl-title"><button v-if="interactive" type="button" class="tsl-title-open" data-test="test-scenario-title" @click.stop="emit('open', row.caseId)">{{ row.title }}</button><template v-else>{{ row.title }}</template><span v-if="timeoutLabels?.[row.caseId]" class="tsl-timeout" :title="timeoutLabels[row.caseId]" data-test="test-scenario-timeout">⏱ {{ timeoutLabels[row.caseId] }}</span><div v-if="executionOf(row) === 'broken' && row.brokenReason" class="tsl-reason" data-test="test-scenario-broken-reason">{{ t(k('broken_reason'), { reason: row.brokenReason }) }}</div></td>
            <td class="tsl-c"><span class="tsl-result" :class="`tsl-result--${pending.has(row.caseId) ? 'running' : executionWordOf(row)}`" :title="executionTip(row) || undefined" data-test="test-scenario-execution">{{ pending.has(row.caseId) ? t(k('result_running')) : t(k(`execution_${executionOf(row)}`)) }}</span></td>
            <td class="tsl-c"><span v-if="reviewsKnown" class="tsl-result" :class="`tsl-result--${resultWordOf(row)}`" data-test="test-scenario-result">{{ t(k(`result_${reviewOf(row)}`)) }}</span><span v-else class="tsl-result tsl-result--unknown" :title="reviewsTip" data-test="test-scenario-result">–</span></td>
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
/** What a row's 결과 is colored as: the review's judgement, a pass after a fix apart from the other passes. */
type ResultWord = TestCaseReviewResult | 'fixed'
/** What a row's 실시 is colored as: a case carried out again after a fail apart from the other 실시. */
type ExecutionWord = TestCaseExecution | 'retested'
/** What a row is counted as: its 결과, or without one whether it ran (`done`; `retested` when it ran again after a fail). */
type TallyWord = ResultWord | 'done' | 'retested'
const TALLY_WORDS: readonly TallyWord[] = ['pass', 'fixed', 'fail', 'retested', 'done', 'not_run']
const pending = computed(() => new Set(props.pendingCaseIds))
// the list is drawn in case-id order, not in the order the scenario document lists its cases (an AI that
// rewrites a scenario may slot a new TC-038 next to TC-018). Numbers compare as numbers (TC-2 before TC-10) and ids
// with the same prefix stay together; equal ids keep the document order. The document itself and the run order are
// left as they are.
const caseIdOrder = new Intl.Collator(undefined, { numeric: true })
const sortedRows = computed(() => [...props.rows].sort((a, b) => caseIdOrder.compare(a.caseId, b.caseId)))
/** 실시 of a row: as given, else read from its recorded result (the server's rule). */
const executionOf = (row: TestScenarioRow): TestCaseExecution => row.execution ?? testSpecExecutionOf(row.result, row.skipReason)
const executionWordOf = (row: TestScenarioRow): ExecutionWord => (executionOf(row) === 'done' && row.retested ? 'retested' : executionOf(row))
/** 결과 of a row: the review's judgement, not run without one. */
const reviewOf = (row: TestScenarioRow): TestCaseReviewResult => row.reviewResult ?? 'not_run'
const resultWordOf = (row: TestScenarioRow): ResultWord => (reviewOf(row) === 'pass' && row.passedAfterFix ? 'fixed' : reviewOf(row))
const tallyOf = (row: TestScenarioRow): TallyWord => {
  const word = resultWordOf(row)
  if (word !== 'not_run' || executionOf(row) === 'not_run') return word
  return executionWordOf(row) === 'retested' ? 'retested' : 'done'
}
const total = computed(() => props.counts?.total ?? props.rows.length)
const reviewsKnown = computed(() => props.reviews === 'ready')
const reviewsTip = computed(() => t(k(props.reviews === 'error' ? 'reviews_error' : 'reviews_loading')))
/** The summary line: every case once by `tallyOf`, and the broken · skipped 실시 again (shown only when there are any). */
const tally = computed(() => {
  const out = { pass: 0, fixed: 0, fail: 0, retested: 0, done: 0, not_run: 0, broken: 0, skipped: 0 }
  for (const row of props.rows) {
    out[tallyOf(row)]++
    const execution = executionOf(row)
    if (execution === 'broken' || execution === 'skipped') out[execution]++
  }
  return out
})
/** Pass and fail always; the other words only when they count a case. Unknown 결과 show pass · fail · not run as "–". */
const tallyWords = computed(() => TALLY_WORDS.filter(word => word === 'pass' || word === 'fail'
  || (reviewsKnown.value ? tally.value[word] > 0 : word === 'not_run')))
/** Who recorded the 실시 and, for a case recorded as skipped, why — also while it reads as broken for its fail. */
function executionTip(row: TestScenarioRow): string {
  return [row.resultBy?.name, row.skipReason].filter(Boolean).join(' · ')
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
.tsl-reason { margin-top: 2px; color: var(--fg2-muted); font-size: 11px; overflow-wrap: anywhere; }
.tsl-row--open { cursor: pointer; }
.tsl-row--open:hover td { background: var(--fg2-hover, rgba(91, 156, 245, 0.08)); }
.tsl-title-open { padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.tsl-row--open:hover .tsl-title-open, .tsl-title-open:focus-visible { color: var(--fg2-status-info-fg, #5b9cf5); text-decoration: underline; }
.tsl-result { display: inline-block; padding: 1px 8px; border: 1px solid var(--fg2-line-strong); border-radius: 999px; white-space: nowrap; color: var(--fg2-muted); }
.tsl-result--pass { border-color: var(--fg2-status-success-fg, #3fb27f); color: var(--fg2-status-success-fg, #3fb27f); }
.tsl-result--fixed { border-color: var(--fg2-purple, #9b72ff); color: var(--fg2-purple, #9b72ff); }
.tsl-result--retested { border-color: var(--fg2-purple, #9b72ff); color: var(--fg2-purple, #9b72ff); }
.tsl-result--done { border-color: var(--fg2-status-info-fg, #5b9cf5); color: var(--fg2-status-info-fg, #5b9cf5); }
.tsl-result--fail, .tsl-result--broken { border-color: var(--fg2-status-danger-fg, #e5677a); color: var(--fg2-status-danger-fg, #e5677a); }
.tsl-result--skipped { border-color: var(--fg2-yellow, #d9a441); color: var(--fg2-yellow, #d9a441); }
.tsl-result--running { border-color: var(--fg2-status-info-fg, #5b9cf5); color: var(--fg2-status-info-fg, #5b9cf5); }
.tsl-evidence, .tsl-open { white-space: nowrap; }
.tsl-edit { padding: 2px 6px; border: 0; border-radius: var(--fg2-theme-r, 6px); background: none; color: var(--fg2-muted); font: inherit; cursor: pointer; }
.tsl-edit:hover { color: var(--fg2-text); background: var(--fg2-line); }
.tsl-evidence { color: var(--fg2-muted); }
.tsl-clip { padding: 0; border: 0; border-bottom: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-info-line, #3b5f99); background: none; color: var(--fg2-status-info-fg, #5b9cf5); font: inherit; cursor: pointer; }
.tsl-empty { color: var(--fg2-muted); text-align: center; }
.tsl-comment { padding: 10px 12px; border: 1px solid var(--fg2-line); border-radius: 8px; }
.tsl-comment h4 { margin: 0 0 6px; color: var(--fg2-muted); font-size: var(--fg2-theme-fs-sub, 11.5px); font-weight: normal; }
.tsl-comment p { margin: 0; white-space: pre-wrap; }
</style>
