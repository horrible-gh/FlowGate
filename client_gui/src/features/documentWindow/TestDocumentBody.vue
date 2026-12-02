<template>
  <div class="special-body" data-test="test-document-body" :data-state="state" :data-kind="doc?.view.kind ?? ''">
    <template v-if="state === 'structured' && doc">
      <TestSpecPanel v-if="doc.view.kind === 'TS'" :doc="doc" />
      <!-- F81: the report is the scenario list with its recorded results (the saved text only when the record has no rows). -->
      <TestReportPanel v-else :doc="doc" :planned-rows="plannedRows" />
    </template>
    <!-- Until the answer is known the Markdown body is mounted but hidden (as in v0.1): a legacy document
         then appears without a flash or a remount; a specification replaces it before it is ever shown. -->
    <TestScenarioList v-else-if="report" :rows="[]" :counts="null" :overall-comment="null" :pending-case-ids="[]" />
    <div v-else v-show="state === 'fallback'" class="test-doc-source" data-test="test-doc-markdown">
      <slot name="fallback" />
    </div>
  </div>
</template>

<script setup lang="ts">
// the test scenario / test report view in the document window: the v0.1
// TestDocumentBody (client/src/main/components/documents/TestDocumentBody.vue). A specification (contract 2)
// TS shows its scenario (TestSpecPanel), a TSR its report (TestReportPanel), both read only; a legacy TS / TSR,
// a document not written yet (a scenario or report before its run) and a failed read keep the Markdown body
// (the fallback slot, the MD Viewer). The structured ↔ Markdown tab of v0.1 is not kept: the window's ✎ is the
// way to the document text.
// Read through the v0.1 endpoint (`GET /documents/{doc_id}/test-document`, testSpecDocumentRead). The window
// reads it again on its document's events and on its period (DocumentWindowBody.refresh → reload); a read
// that fails while a view is shown keeps it.
// F81: a report is the scenario list with the recorded results and the AI's comment
// (the answer's `scenario_report`). F81-23: only a report the answer has no rows for is read from its saved text.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { documentContentRead, testSpecDocumentRead, type TestScenarioRow, type TestSpecDocument } from '@/features/document'
import TestReportPanel from './TestReportPanel.vue'
import TestScenarioList from './TestScenarioList.vue'
import TestSpecPanel from './TestSpecPanel.vue'
import { testDocumentStructured, testReportPlannedRows, testReportTextRows, testScenarioRows } from './specialDocumentModel'

const props = defineProps<{
  docId: string
  /** The document's title: the server writes a report's title as the first heading of its text. */
  title?: string | null
  /** The document's type: a TSR never falls back to its Markdown text (F81-23). */
  typeCode?: string | null
}>()

const report = computed(() => (props.typeCode ?? '').trim().toUpperCase() === 'TSR')
const doc = ref<TestSpecDocument | null>(null)
const plannedRows = ref<TestScenarioRow[]>([])
const state = ref<'loading' | 'structured' | 'fallback'>('loading')
// Request order: only the latest read may set the view.
let generation = 0

async function reload(): Promise<void> {
  const seq = ++generation
  const docId = props.docId
  try {
    const read = await testSpecDocumentRead(docId)
    const structured = testDocumentStructured(read)
    const planned = read.view.kind === 'TSR' && !testScenarioRows(read).length ? await reportRowsWithoutRecord(docId, read) : []
    if (seq !== generation) return
    plannedRows.value = planned
    doc.value = read
    state.value = structured ? 'structured' : 'fallback'
  } catch {
    if (seq !== generation) return
    // Fail open to the Markdown body; a view that was already showing stays.
    if (state.value !== 'structured') state.value = 'fallback'
  }
}

/**
 * A report the answer gives no rows for: the cases and results its saved text says (a contract 1 report keeps
 * them only there); a report with no case table yet lists its scenario's cases, every one not run.
 */
async function reportRowsWithoutRecord(docId: string, read: TestSpecDocument): Promise<TestScenarioRow[]> {
  const written = await documentContentRead(docId).then((body) => testReportTextRows(body.content), () => null)
  if (written) return written
  const tsDocId = read.view.tsDocId
  return tsDocId ? testReportPlannedRows(await testSpecDocumentRead(tsDocId).catch(() => null)) : []
}

watch(
  () => props.docId,
  () => {
    doc.value = null
    state.value = 'loading'
    void reload()
  },
)

onMounted(() => {
  void reload()
})

onBeforeUnmount(() => {
  generation += 1
})

defineExpose({ reload })
</script>

<style scoped>
.special-body {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  box-sizing: border-box;
}

.test-doc-source {
  height: 100%;
  min-height: 0;
}

.test-report-source {
  border-top: 1px solid var(--fg2-line);
}
</style>
