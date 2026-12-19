<template>
  <div class="ts-spec" data-test="test-spec-panel">
    <div v-if="flags.length" class="ts-flags" data-test="test-spec-summary">
      <TestMarkBadge v-for="flag in flags" :key="flag.mark.key" :mark="flag.mark" :text="flag.text" :tooltip="t(k(flag.mark.key), flag.params)" />
    </div>
    <TestScenarioList :rows="rows" :counts="doc.view.scenario?.counts ?? null" :overall-comment="doc.view.scenario?.overallComment ?? null" :pending-case-ids="doc.pendingCaseIds" :reviews="reviewsState" />
  </div>
</template>

<script setup lang="ts">
// the scenario in the document window is the scenario list — the same component the inspector's scenario
// window draws (TestScenarioList), read only here. A stale / unchecked result, a live run and format errors
// stay marks with their words in the tooltips. The 결과 of each case (the review) is not in the test-document view: it is read
// from the scenario's case reviews each time the view is read again, and shown only once that read answered for this view
// (same scenario, same result record). While it is read the 결과 are "checking"; a failed read says so — neither counts as
// not run, and the 실시 stays the view's own.
import { computed, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { testSpecCaseReviewsMatch, testSpecCaseKey, testSpecCaseReviewsRead, type TestCaseReview, type TestCaseReviewsState, type TestSpecDocument } from '@/features/document'
import TestMarkBadge from './TestMarkBadge.vue'
import TestScenarioList from './TestScenarioList.vue'
import { testDocumentFlags, testScenarioRows } from './specialDocumentModel'

const props = defineProps<{ doc: TestSpecDocument }>()
const { t } = useI18n()
const k = (key: string) => `gui.document_window.${key}`
const flags = computed(() => testDocumentFlags(props.doc))
const reviews = shallowRef<ReadonlyMap<string, TestCaseReview>>(new Map())
const reviewsState = shallowRef<TestCaseReviewsState>('loading')
let reviewRead = 0
watch(() => props.doc.view, async (view) => {
  const read = ++reviewRead
  reviews.value = new Map()
  reviewsState.value = 'loading'
  try {
    const list = await testSpecCaseReviewsRead(view.tsDocId ?? view.docId)
    if (read !== reviewRead) return
    // reviews of another scenario or record than the one this view lists are not this view's 결과.
    if (!testSpecCaseReviewsMatch(list, view)) return
    reviews.value = new Map(list.cases.map((row) => [testSpecCaseKey(row.caseId), row]))
    reviewsState.value = 'ready'
  } catch {
    if (read === reviewRead) reviewsState.value = 'error'
  }
}, { immediate: true })
const rows = computed(() => testScenarioRows(props.doc).map((row) => {
  if (reviewsState.value !== 'ready') return { ...row, reviewResult: undefined }
  const review = reviews.value.get(testSpecCaseKey(row.caseId))
  return review ? { ...row, execution: review.execution, reviewResult: review.reviewResult, reviewNote: review.reviewNote, reviewedBy: review.reviewedBy, reviewedAt: review.reviewedAt } : { ...row, reviewResult: row.reviewResult ?? 'not_run' }
}))
</script>

<style scoped>
.ts-spec { display: flex; flex-direction: column; gap: 10px; padding: 14px 16px; }
.ts-flags { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
</style>
