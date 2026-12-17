<template>
  <ModelessShell kind-color="#f0a23a" v-if="card && state && draft" ref="shell" :open="state.open" :minimized="state.minimized"
    :title="`${t(k('name'))} · ${caseLabel}`" :initial-x="geometry('x', 220)" :initial-y="geometry('y', 130)" :initial-width="geometry('width', 640)" :initial-height="geometry('height', 600)"
    :close-on-escape="false" @update:minimized="state.minimized = $event" @close="close">
    <!-- the kind, then — muted, as the write window names its card — which case: its id and title once. -->
    <template #header><span class="heading" data-test="case-heading"><span class="heading-kind">{{ t(k('name')) }}</span><span class="heading-case" :title="caseLabel" data-test="case-window-id">{{ caseLabel }}</span>
      <!-- Read-only, or an AI run holding the Flow's write lock, is one badge on the heading line; why is its tooltip. -->
      <span v-if="lockNote" class="lock" :title="lockNote" data-test="case-readonly">🔒 {{ t(k('read_only')) }}</span></span></template>
    <div class="case" data-test="case-window">
      <InspectorPaneState v-if="card.test.status.value === 'error'" state="error" retryable @retry="card.reload()" />
      <template v-if="card.writing.value === 'rewrite-case' && card.writingCaseId.value === state.caseId"><p class="placeholder" data-test="case-writing">{{ t(k('writing')) }}</p></template>
      <template v-else>
        <!-- case window v8: title · edit (content · procedure · expected · command, each in its own window) · check (+ ▶ run) ·
             result · evidence (one row per kind) · remarks. The texts are not shown here; their windows open beside this one. -->
        <label><span>{{ t(k('title')) }}</span><Input v-model="draft.title" :disabled="locked" data-test="case-title" /></label>
        <div class="field" role="group" :aria-label="t(k('edit'))"><span>{{ t(k('edit')) }}</span><div class="openers">
          <button v-for="field in editFields" :key="field" type="button" class="opener" :class="{ 'opener--open': openTexts.includes(field) }" :aria-pressed="openTexts.includes(field)"
            :data-test="`case-edit-${fieldTest(field)}`" @click="toggleText(field)"><span class="pen" aria-hidden="true">✎</span>{{ textLabel(field) }}<span class="window-mark" aria-hidden="true" /></button>
        </div></div>
        <div class="field" role="group" :aria-label="t(k('mode'))"><span>{{ t(k('mode')) }}</span><div class="control">
          <span class="mode-line"><InspectorSegment :model-value="shownMode" :options="checkOptions" :disabled="locked" :aria-label="t(k('mode'))" data-test="case-mode" @update:model-value="pickMode" />
            <!-- [▶ 실행] of a saved code case. FlowGate runs the command and attaches the exit summary; the result and the
                 evidence rows are read again when it ends. Off while it runs, or while the command shown is not the saved one. -->
            <Button v-if="draft.check === 'code' && !adding" size="sm" variant="secondary" class="steady" :disabled="!runEnabled" :loading="runningCase" :title="runTitle || t(k('run'))" data-test="case-run" @click="runCase">{{ t(k('run')) }}</Button></span>
          <!-- The reason lines keep their place and their height: one line, empty when none, a long one cut with its whole text
               as the tooltip. A line coming, going or growing moves nothing under it. -->
          <span v-if="draft.check === 'code' && !adding" class="reason-slot"><span v-if="runReason && !runningCase" class="hint slot-text" :title="runReason" data-test="case-run-reason">{{ runReason }}</span></span>
          <!-- Why the command cannot run, and why a run failed: shown as before, now under the check line. -->
          <InspectorReason v-if="draft.check === 'code' && commandCode" tone="danger" :text="commandText" data-test="case-command-error" />
          <InspectorReason v-if="runFailure" tone="danger" :text="runFailure" data-test="case-run-failure" />
        </div></div>
        <!-- a code case's own time limit, right under the check (a manual case runs no command, so it has none).
             [number][unit ▾], 1 to 30 minutes; a value outside is moved to the nearest edge and the line under it says so. -->
        <div v-if="draft.check === 'code'" class="field" role="group" :aria-label="t(k('timeout'))" :title="t(k('timeout_hint'))" data-test="case-timeout-field"><span>{{ t(k('timeout')) }}</span><div class="control">
          <InspectorDurationInput :model-value="draft.timeout_sec" :min="CASE_TIMEOUT.min" :max="CASE_TIMEOUT.max" :disabled="locked || timeoutReading" :label="t(k('timeout'))" test-id="case-timeout" @update:model-value="setTimeoutSec" />
        </div></div>
        <!-- The result is on the window from the start: four buttons, anyone may press one, and who did is shown. -->
        <div class="field" role="group" :aria-label="t(k('result'))"><span>{{ t(k('result')) }}</span><div class="control">
          <!-- The pressed result shows its request in flight on itself (a spinner in its place); a skip, on its [기록]. -->
          <InspectorSegment :model-value="skipping ? 'skip' : shownResult" :options="resultOptions" :disabled="!resultEnabled" :loading="recordingResult === 'skip' ? null : recordingResult" :aria-label="t(k('result'))" data-test="case-result" @update:model-value="pickResult" />
          <!-- who recorded the result, the previous-source tag and a skip's reason share one line that is always there, so a
               result recorded, reset or turning stale during a run moves nothing under it. -->
          <span v-if="!adding" class="reason-slot" data-test="case-result-line"><span class="hint slot-text result-line" :title="resultLine || undefined">
            <span v-if="resultBy" data-test="case-result-by">{{ resultBy }}</span>
            <span v-if="row?.stale" data-test="case-result-stale">{{ staleWords }}</span>
            <span v-if="skipShown" data-test="case-skip-shown">{{ skipShown }}</span></span></span>
          <!-- whenever a code case cannot pass, why — as one line under the buttons (while the evidence is still being
               read, that it is being checked) — with the output row's ＋ Add as a link that never goes to a second line. -->
          <span v-if="savedCheck !== 'manual' && !adding" class="reason-slot"><span v-if="passBlock && !passHeld" class="hint pass-reason" data-test="case-pass-reason" :data-reason="passChecking ? 'checking' : passBlock"><span class="slot-text" :title="passWords">{{ passWords }}</span>
            <label v-if="passAddsOutput" class="pass-add" :class="{ 'pass-add--off': evidence.busy.value || !evidence.ready.value }" data-test="case-pass-add-output"><input type="file" multiple :disabled="evidence.busy.value || !evidence.ready.value" data-test="case-pass-add-output-input" @change="addOutput" />{{ outputAddWords }}</label></span></span>
          <span v-if="skipping" class="skip"><Input v-model="skipReason" :placeholder="t(k('skip_reason_placeholder'))" data-test="case-skip-reason" @keydown.enter.prevent="recordSkip" />
            <Button size="sm" variant="primary" class="steady" :disabled="!skipReason.trim() || !resultEnabled" :loading="recordingResult === 'skip'" data-test="case-skip-submit" @click="recordSkip">{{ t(k('record')) }}</Button>
            <Button size="sm" variant="secondary" data-test="case-skip-cancel" @click="skipping = false">{{ t(k('cancel')) }}</Button></span>
          <span class="reason-slot"><span v-if="resultReason" class="hint slot-text" :title="resultReason" data-test="case-result-reason">{{ resultReason }}</span></span>
          <InspectorReason v-if="resultFailure" tone="danger" :text="resultFailure" data-test="case-result-failure" />
        </div></div>
        <div v-if="evidenceSource" class="field" role="group" :aria-label="t(k('evidence'))"><span>{{ t(k('evidence')) }}</span>
          <EvidenceRows :evidence="evidence" :open="openKinds" @toggle="toggleKind" /></div>
        <!-- Remarks: one line only. It opens the modeless remark window beside this one. -->
        <div class="field" role="group" :aria-label="t(k('remarks'))"><span>{{ t(k('remarks')) }}</span><div class="control">
          <button type="button" class="remark-line" :class="{ 'remark-line--none': !remarkTally.open && !remarkTally.resolved }" :disabled="adding" data-test="case-remarks" @click="openRemarks">{{ remarkLabel }}</button>
        </div></div>
      </template>
      <template v-if="conflict"><InspectorReason tone="danger" :text="t(k('conflict'))" data-test="case-conflict" /><Button size="sm" variant="secondary" data-test="case-reload" @click="resetDraft">{{ t(k('reload')) }}</Button></template>
      <InspectorReason v-if="!conflict && saveReason" :text="saveReason" />
      <template v-if="refusal && !conflict && (!commandCode || otherErrors.length)"><InspectorReason tone="danger" :text="refusalText" data-test="case-refusal" /><ul class="errors"><li v-for="(error, i) in otherErrors" :key="i">{{ error.caseId }} · {{ error.field }} · {{ error.message }}</li></ul></template>
      <div v-if="confirming" class="confirm" role="group" data-test="case-delete-confirm"><span>{{ t(k('delete_confirm'), { id: draft.original.case_id }) }}</span>
        <Button size="sm" variant="secondary" @click="confirming = false">{{ t(k('cancel')) }}</Button>
        <Button size="sm" variant="danger" :disabled="conflict || !card.can('caseDelete').enabled" :title="deleteReason" data-test="case-delete-submit" @click="remove">{{ t(k('delete')) }}</Button>
      </div>
      <!-- Existing card footer: [삭제] · [저장] · [닫기]. Unimplemented actions stay hidden. -->
      <div class="case-bar">
        <Button v-if="!adding" size="sm" variant="secondary" class="case-delete" :disabled="!card.can('caseDelete').enabled || conflict || confirming" :title="deleteReason" data-test="case-delete" @click="confirming = true">{{ t(k('delete')) }}</Button>
        <Button v-if="testCardReadOnly(target) !== 'archived'" size="sm" variant="primary" :disabled="!valid || locked || unchanged || conflict || checking || timeoutReading" :loading="checking || timeoutReading" :title="saveTitle || (unchanged ? unchangedWords : '')" data-test="case-save" @click="save">{{ t(k('save')) }}</Button>
        <Button size="sm" variant="secondary" data-test="case-close" @click="close">{{ t(k('close')) }}</Button>
      </div>
      <!-- The text and evidence windows of this case: modeless, beside the case window, any number at once. -->
      <template v-if="!state.minimized && state.caseId">
        <!-- A text window: the item's name as its title, several lines; it writes the case draft and [저장] here saves it. -->
        <ModelessShell v-for="field in openTexts" :key="`text:${field}`" kind-color="#3b82f6" :open="true" :title="`${textLabel(field)} · ${caseLabel}`"
          :initial-x="placed[`text:${field}`]?.x ?? 0" :initial-y="placed[`text:${field}`]?.y ?? 0" :initial-width="placed[`text:${field}`]?.width ?? 420" :initial-height="320" :close-on-escape="false" @close="toggleText(field)">
          <template #header><span class="heading" :data-test="`case-text-window-${fieldTest(field)}`"><span class="heading-kind">{{ textLabel(field) }}</span><span class="heading-case">{{ caseLabel }}</span></span></template>
          <div class="text-window">
            <Textarea :model-value="draft[field]" :rows="10" :class="{ mono: field === 'run_command' }" :placeholder="textPlaceholder(field)" :disabled="locked"
              :data-test="`case-${fieldTest(field)}`" @update:model-value="setText(field, $event)" />
            <div class="text-bar"><Button size="sm" variant="secondary" :data-test="`case-text-close-${fieldTest(field)}`" @click="toggleText(field)">{{ t(k('close')) }}</Button></div>
          </div>
        </ModelessShell>
        <template v-if="evidenceSource">
          <EvidenceWindow v-for="kind in openKinds" :key="`evidence:${kind}`" :evidence="evidence" :kind="kind" :case-id="caseLabel"
            :x="placed[`evidence:${kind}`]?.x ?? 0" :y="placed[`evidence:${kind}`]?.y ?? 0" :width="placed[`evidence:${kind}`]?.width ?? 420" @close="toggleKind(kind)" />
        </template>
      </template>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import { settingsMyCodeCaseTimeout, testSpecCaseKey, testSpecCasePayload, type TestCaseResult, type TestEvidenceKind } from '@/features/document'
import Textarea from '@/components/ui/Textarea.vue'
import { documentHistoryWhen, TestEvidenceRows as EvidenceRows, TestEvidenceWindow as EvidenceWindow, useTestEvidence } from '@/features/documentWindow'
import InspectorReason from '@/components/inspector/InspectorReason.vue'
import InspectorPaneState from '@/components/inspector/InspectorPaneState.vue'
import InspectorSegment from '../../../parts/InspectorSegment.vue'
import InspectorDurationInput from '../../../parts/InspectorDurationInput.vue'
import type { InspectorTarget } from '../../../inspectorTarget'
import { testCardReadOnly } from '../testCardSession'
import { testSpecLiveRun, type TestSpecRunFacts } from '../testSpecModel'
import { loadUserNames, personName } from './userNames'
import { besideSpot, caseChanged, caseDraft, evidenceToOpen, newCaseDraft, addedCase, mergeCase, pinMatches, runChanged, scenarioSnapshot, sessionDraft, timeoutChanged, useScenarioWindow, notifySaved, CASE_TIMEOUT, NEW_CASE_TIMEOUT, type CaseDraft } from './scenarioWindowModel'
const props = defineProps<{ target: InspectorTarget }>()
const { t, locale } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.case.${key}`
const { card, shell, state, close, current, geometry } = useScenarioWindow(() => props.target, 'case')
const confirming = ref(false), checking = ref(false)
const adding = computed(() => state.value?.caseId === '__new__')
/**
 * a new code case's first time limit is my effective one (My Settings › Card run time), read when a
 * new case opens. A new case drawn before the answer takes it too while its time limit is untouched.
 * Until the read ends, the new case's time limit cannot be changed and it cannot be saved ([저장] waits for the read), so a
 * new case is never saved with the system's 5 minutes while my own value is still coming; only a failed read leaves 5 minutes.
 */
const myCaseTimeout = ref<number | null>(null)
let myCaseTimeoutRead: Promise<void> | null = null
const myCaseTimeoutReading = ref(false)
const timeoutReading = computed(() => adding.value && myCaseTimeoutReading.value)
watch(adding, (now) => {
  if (!now) return
  myCaseTimeoutReading.value = true
  const read: Promise<void> = settingsMyCodeCaseTimeout().then((seconds) => {
    if (seconds === null) return
    myCaseTimeout.value = seconds
    const d = adding.value ? draft.value : null
    if (d && d.timeout_sec === d.timeoutShown && d.timeout_sec === NEW_CASE_TIMEOUT && seconds !== d.timeout_sec) {
      const first = Math.min(CASE_TIMEOUT.max, Math.max(CASE_TIMEOUT.min, seconds))
      d.timeout_sec = first
      d.timeoutShown = first
    }
  }).finally(() => {
    if (myCaseTimeoutRead !== read) return
    myCaseTimeoutRead = null
    myCaseTimeoutReading.value = false
  })
  myCaseTimeoutRead = read
}, { immediate: true })
const draft = computed(() => {
  const c = card.value, item = c?.cases.value.find(item => item.caseId === state.value?.caseId)
  if (c && adding.value) return sessionDraft<CaseDraft>(c.drafts, 't2:case:__new__', () => newCaseDraft(c.cases.value, c.view.value?.details?.title ?? null, c.view.value?.tsDocId ?? null, myCaseTimeout.value))
  return c && item ? sessionDraft<CaseDraft>(c.drafts, `t2:case:${item.caseId}`, () => caseDraft(item, c.cases.value, c.view.value?.details?.title ?? null, c.view.value?.tsDocId ?? null, c.view.value?.caseTimeouts?.[item.caseId] ?? null)) : null
})
/** Which case the window edits: its id and, once written, its title. */
const caseLabel = computed(() => [draft.value?.original.case_id, draft.value?.original.title?.trim()].filter(Boolean).join(' · '))
// Loading, failed and partial reads cannot prove that the target disappeared.
watch(() => [card.value?.test.status.value, card.value?.view.value, card.value?.writing.value,
  card.value?.busy.value, state.value?.open, state.value?.caseId] as const, () => {
  const c = card.value, id = state.value?.caseId
  if (adding.value || !c || !state.value?.open || !id || c.test.status.value !== 'ready' || c.writing.value
    || c.test.view.value?.details?.complete !== true || c.formatErrors.value.length
    || c.busy.value === 'caseDelete' || c.cases.value.some(item => item.caseId === id)) return
  close()
  notifySaved(t(k('missing'), { id }), 'info')
}, { immediate: true, flush: 'sync' })
/** The draft's pin must be the very snapshot the draft was shown from (§2.15.3); a pin of another snapshot is a conflict, never a rebase. */
const pinStale = computed(() => !!draft.value?.pin && !pinMatches(draft.value))
const pinReady = computed(() => !!draft.value?.pin && !pinStale.value)
async function ensurePin(d: CaseDraft | null) {
  const c = card.value
  if (!d || !c || d.pin || d.pinState === 'loading') return
  d.pinState = 'loading'
  const pin = await c.pinCases()
  if (d.pin) return
  if (pin) { d.pin = pin; d.pinState = 'idle' } else d.pinState = 'failed'
}
watch(draft, (d) => { void ensurePin(d) }, { immediate: true })
// A failed pin read is tried again when the window is opened again (a pin that exists is never replaced).
watch(() => state.value?.open, (open) => { if (open && draft.value?.pinState === 'failed') { draft.value.pinState = 'idle'; void ensurePin(draft.value) } })
const conflict = computed(() => pinStale.value || !!draft.value && !!card.value && card.value.test.status.value === 'ready' && card.value.view.value?.details?.complete === true && (draft.value.docId !== card.value.view.value?.tsDocId || draft.value.snapshot !== scenarioSnapshot(card.value.cases.value, card.value.view.value?.details?.title ?? null)))
// What a case must carry (server REQUIRED_CASE_FIELDS): its title, procedure and expected result; the check is always set.
const valid = computed(() => pinReady.value && !!draft.value && (['title', 'procedure', 'expected'] as const).every(field => !!draft.value![field].trim()))
function builderFor(deleting: boolean, d: CaseDraft) {
  // Derived from the pin's own cases (the same v2 response as the base revision), never from the separately read v1 view.
  return (cases: Parameters<typeof mergeCase>[0]) => deleting ? cases.filter(item => item.caseId !== d.original.case_id).map(testSpecCasePayload) : adding.value ? addedCase(cases, d) : mergeCase(cases, d)
}
const locked = computed(() => !card.value?.can(adding.value ? 'caseAdd' : 'caseSave').enabled)
/** An existing case with nothing changed: [저장] is off (a save would only raise the revision and drop the run's results). */
const unchanged = computed(() => !adding.value && !!draft.value && !caseChanged(draft.value))
const unchangedWords = computed(() => { const lang = locale.value.split('-')[0]; return lang === 'ko' ? '바꾼 내용이 없습니다' : lang === 'ja' ? '変更がありません' : 'Nothing has changed' })
/**
 * a read-only view says so once — a 🔒 badge on the heading line, its reason as the tooltip. The sentence is no longer
 * repeated under the result, the run button and the save bar (the reasons below stay silent while the view is read only).
 */
const readOnlyNote = computed(() => {
  const why = testCardReadOnly(props.target)
  return !why ? '' : why === 'revision' ? t(k('read_only_revision')) : t(`gui.inspector.testSpec.reason.read_only_${why}`)
})
/**
 * an AI run holding the Flow's write lock (mutation_locked) is said in the same place: the badge, its reason as the
 * tooltip. A chat answer holds no lock and shows nothing.
 */
const lockNote = computed(() => readOnlyNote.value || (card.value?.test.guard.value?.aiRunning ? t('gui.inspector.testSpec.reason.ai_running') : ''))
/**
 * Whether a reason stays off the window's lines: the badge already says it (read only, AI run), or it is a request
 * in flight (`reason.busy`), which the button's loading shows. The buttons keep it as their tooltip.
 */
const quiet = (key: string | null | undefined) => !key || key === 'reason.busy' || !!lockNote.value
const saveOp = computed(() => adding.value ? 'caseAdd' as const : 'caseSave' as const)
const saveTitle = computed(() => conflict.value ? t(k('conflict')) : !valid.value ? t(k('required_fields')) : readOnlyNote.value ? '' : reason(saveOp.value))
const saveReason = computed(() => conflict.value || !valid.value || !quiet(card.value?.can(saveOp.value).reason) ? saveTitle.value : '')
const deleteReason = computed(() => conflict.value ? t(k('conflict')) : readOnlyNote.value ? '' : reason('caseDelete'))
function reason(op: 'caseSave' | 'caseAdd' | 'caseDelete' | 'rewriteCase') { const key = card.value?.can(op).reason; return key ? t(`gui.inspector.testSpec.${key}`) : '' }
const refusal = computed(() => ['caseSave', 'caseAdd', 'caseDelete'].includes(card.value?.refusal.value?.operation ?? '') ? card.value?.refusal.value : null)
const refusalText = computed(() => refusal.value ? [t(`gui.inspector.testSpec.${refusal.value.key}`), refusal.value.message].filter(Boolean).join(' · ') : '')
// Why the command cannot run (B0005 §2): the server's run judgment, found before [저장] writes or by the save's refusal.
const commandCode = ref<string | null>(null)
const commandText = computed(() => t(`gui.inspector.testSpec.reason.${['command_missing', 'command_invalid'].includes(commandCode.value ?? '') ? commandCode.value : 'automation_unbound'}`))
const otherErrors = computed(() => refusal.value?.fieldErrors.filter(error => error.field !== 'run_command') ?? [])
watch(() => [draft.value?.run_command, draft.value?.check, state.value?.caseId], () => { commandCode.value = null })
/** An unchanged command keeps the server's judgment of it; a changed one must be written, the server judges it on save. */
function commandProblem(d: CaseDraft): string | null {
  if (d.check !== 'code') return null
  if (!adding.value && !runChanged(d)) {
    const capability = card.value?.view.value?.caseCapabilities[d.original.case_id]
    return !capability || ['case_selectable', 'suite_only'].includes(capability) ? null : capability
  }
  return d.run_command.trim() ? null : 'command_missing'
}
// The two checks. An earlier case's mode is already read as one of them (automated -> code, the rest -> manual).
// shown as stored — Run code / AI check / Human confirmation (an external check keeps its own word). The stored `check` + `checker` pair is what is set.
type CaseMode = 'code' | 'ai' | 'human' | 'external'
const shownMode = computed<CaseMode>(() => draft.value?.check === 'code' ? 'code' : draft.value?.checker === 'ai' ? 'ai' : draft.value?.checker === 'external' ? 'external' : 'human')
const checkOptions = computed(() => [
  { value: 'code', label: t(k('code')) }, { value: 'ai', label: t(k('ai')) }, { value: 'human', label: t(k('human')) },
  ...(shownMode.value === 'external' ? [{ value: 'external', label: t(k('external')) }] : []),
])
function pickMode(value: string) {
  const d = draft.value
  if (!d || locked.value) return
  if (value === 'code') { d.check = 'code'; return }
  if (value === 'ai' || value === 'human' || value === 'external') { d.check = 'manual'; d.checker = value }
}

// ── Result: not run / pass / fail / skip ───────────────────────────────────────────────────────────
const row = computed(() => card.value?.scenarioRows.value.find(item => item.caseId === state.value?.caseId) ?? null)
const shownResult = computed<TestCaseResult>(() => row.value?.result ?? 'not_run')
const passReason = ref<string | null>('evidence_unavailable')
// Two sources compared one by one: a view read again for the same case and TS keeps the last judgment (a getter
// returning a new array would count every read as a change).
watch([() => state.value?.caseId, () => card.value?.view.value?.tsDocId], () => { passReason.value = 'evidence_unavailable' }, { flush: 'sync' })
/** The evidence state is still being read (no answer and no failure yet): the line says it is being checked. */
const passChecking = computed(() => passReason.value === 'evidence_unavailable' && !!evidenceSource.value && !evidence.ready.value && !evidence.failure.value)
const passWords = computed(() => {
  const lang = locale.value.split('-')[0]
  if (passChecking.value) return lang === 'ko' ? '증거 상태를 확인하는 중입니다.' : lang === 'ja' ? '証拠の状態を確認しています。' : 'Checking the evidence status.'
  if (passReason.value === 'exit_zero_required') return lang === 'ko' ? '정상 종료(종료 코드 0)가 필요합니다.' : lang === 'ja' ? '正常終了（終了コード0）が必要です。' : 'A normal exit (code 0) is required.'
  if (passReason.value === 'output_evidence_required') return lang === 'ko' ? '현재 시도의 출력 증거 파일이 필요합니다.' : lang === 'ja' ? '現在の試行の出力証拠ファイルが必要です。' : 'An output evidence file for this attempt is required.'
  return lang === 'ko' ? '증거 상태를 확인할 수 없습니다.' : lang === 'ja' ? '証拠の状態を確認できません。' : 'Evidence status is unavailable.'
})
/**
 * the server's evidence reason is advisory for human result entry. Keep the existing code-case
 * guidance under the buttons without disabling pass or rejecting its click.
 */
const savedCheck = computed(() => card.value?.cases.value.find(item => item.caseId === state.value?.caseId)?.check ?? row.value?.check ?? null)
const passBlock = computed(() => savedCheck.value === 'manual' ? null : passReason.value)
/**
 * The reason line's link does what the output row's ＋ Add does: it picks files and adds them as output evidence. It is
 * on the line for every reason a code case cannot pass (output evidence, exit code 0, evidence state); like the output
 * row's ＋ Add it is off while the evidence is being read or uploaded.
 */
const passAddsOutput = computed(() => !!passBlock.value && !!evidenceSource.value && !evidence.locked.value)
function addOutput(event: Event) { const input = event.target as HTMLInputElement; void evidence.upload(Array.from(input.files ?? []), 'output'); input.value = '' }
const outputAddWords = computed(() => { const lang = locale.value.split('-')[0]; return lang === 'ko' ? '＋ 출력 증거 추가' : lang === 'ja' ? '＋ 出力証拠を追加' : '＋ Add output evidence' })
const resultOptions = computed(() => (['not_run', 'pass', 'fail', 'skip'] as const).map(value => ({ value, label: t(k(`result_${value}`)) })))
const resultAvailability = computed(() => adding.value || !state.value?.caseId ? { enabled: false, reason: 'guard.save_first' } : card.value?.can('resultEntry', state.value.caseId) ?? { enabled: false, reason: 'reason.busy' })
const resultEnabled = computed(() => resultAvailability.value.enabled && !recording.value)
/**
 * Why the result buttons are off — said once: when a code case's ▶ line already says the same sentence (a live run
 * holds ▶ and the result alike with `reason.run_active`), it is said there only. A manual case has no ▶ line, so it
 * is said here.
 */
const resultReason = computed(() => {
  const key = resultAvailability.value.reason
  if (quiet(key)) return ''
  const text = t(`gui.inspector.testSpec.${key}`)
  return draft.value?.check === 'code' && !adding.value && text === runReason.value ? '' : text
})
// a record that holds an internal id (a UUID or `usr_…`) where the name belongs is shown by the person's name,
// looked up from the project's members; an id that cannot be resolved is left out — the id itself is never shown.
watch(() => props.target.projectId, (projectId) => { void loadUserNames(projectId) }, { immediate: true })
/**
 * Who pressed the result, as recorded: "Human · Name · Timestamp" with `result_by.name`, else "Human · Timestamp".
 * An internal id is shown as the person's name.
 */
const resultBy = computed(() => {
  const by = row.value?.resultBy
  if (!by || row.value?.result === 'not_run') return ''
  const name = personName(by.name) || null
  return [t(k(`by_${by.kind}`)), name, row.value?.resultAt ? documentHistoryWhen(row.value.resultAt) : null].filter(Boolean).join(' · ')
})
const skipping = ref(false), skipReason = ref(''), resultFailure = ref('')
const staleWords = computed(() => row.value?.stale ? t('gui.inspector.testSpec.window.report.tag_previous_stale') : '')
const skipShown = computed(() => !skipping.value && row.value?.result === 'skip' && row.value.skipReason ? `${t(k('skip_reason'))}: ${row.value.skipReason}` : '')
/** The one result line (who, the previous-source tag, a skip's reason): its whole text is the tooltip when it is cut. */
const resultLine = computed(() => [resultBy.value, staleWords.value, skipShown.value].filter(Boolean).join(' · '))
/** The result whose request is in flight (its button shows it), or null; one request at a time. */
const recordingResult = ref<TestCaseResult | null>(null)
const recording = computed(() => recordingResult.value !== null)
watch(() => state.value?.caseId, () => { confirming.value = false; skipping.value = false; skipReason.value = ''; resultFailure.value = '' })
async function record(result: TestCaseResult, reasonText?: string) {
  const c = card.value, id = state.value?.caseId
  if (!current() || !c || !id || adding.value || recording.value || !c.can('resultEntry', id).enabled) return
  recordingResult.value = result; resultFailure.value = ''
  try {
    const ok = await c.enterResult({ case_id: id, result, ...(result === 'skip' ? { skip_reason: reasonText ?? '' } : {}) })
    if (!current()) return
    if (ok) { skipping.value = false; skipReason.value = '' }
    else { const key = c.test.failure.value?.key; resultFailure.value = key ? t(`gui.inspector.testSpec.${key}`) : t(k('result_failed')) }
  } finally { if (current()) recordingResult.value = null }
}
/** A skip is recorded with its one-line reason; the other three at once. */
function pickResult(value: string) {
  if (value === 'skip') { skipping.value = true; return }
  skipping.value = false
  if (value === 'not_run' || value === 'pass' || value === 'fail') void record(value)
}
function recordSkip() { if (skipReason.value.trim()) void record('skip', skipReason.value.trim()) }

// ── [▶ 실행]: the same case run the AI's test run asks for (POST /test-spec/cases/{case_id}/run) ──────────────────────
const runAvailability = computed(() => adding.value || !state.value?.caseId ? { enabled: false, reason: 'guard.save_first' } : card.value?.can('rerunCase', state.value.caseId) ?? { enabled: false, reason: 'reason.busy' })
const runningCase = computed(() => card.value?.test.busy.value === 'rerunCase')
/** A changed command or check is judged by the server on save; the run uses the saved one, so save first. */
const runUnsaved = computed(() => !!draft.value && !adding.value && (runChanged(draft.value) || timeoutChanged(draft.value)))
const runEnabled = computed(() => runAvailability.value.enabled && !runningCase.value && !runUnsaved.value && !checking.value)
/** ▶'s tooltip: every reason it is off (read only aside, the badge says it); the line under it leaves out the quiet ones. */
const runTitle = computed(() => { if (runUnsaved.value) return t(k(draft.value && runChanged(draft.value) ? 'run_save_first' : 'run_save_first_timeout')); const key = runAvailability.value.reason; return key && !readOnlyNote.value ? t(`gui.inspector.testSpec.${key}`) : '' })
const runReason = computed(() => runUnsaved.value || !quiet(runAvailability.value.reason) ? runTitle.value : '')
/** the time limit box gives seconds already moved inside 1..30 minutes. */
function setTimeoutSec(seconds: number) { if (draft.value && !locked.value) draft.value.timeout_sec = seconds }
const runFailure = ref('')
async function runCase() {
  const c = card.value, id = state.value?.caseId
  if (!current() || !c || !id || !runEnabled.value) return
  runFailure.value = ''
  const ok = await c.rerunCase(id)
  if (!current()) return
  if (!ok) { const key = c.test.failure.value?.operation === 'rerunCase' ? c.test.failure.value.key : null; runFailure.value = key ? t(`gui.inspector.testSpec.${key}`) : t(k('run_failed')) }
  // The result, the exit summary and the log box: the whole card is read again (the evidence box follows the view).
  await c.reload()
}
watch(() => state.value?.caseId, () => { runFailure.value = '' })

// ── Edit buttons: each text in its own modeless window beside this one (v8) ─────────────────────────
/** The command button is there for a code case only, as the command field was. */
const editFields = computed<CaseTextField[]>(() => ['content', 'procedure', 'expected', ...(draft.value?.check === 'code' ? ['run_command' as const] : [])])
type CaseTextField = 'content' | 'procedure' | 'expected' | 'run_command'
const textLabel = (field: CaseTextField) => t(k(field === 'run_command' ? 'edit_command' : field))
const textPlaceholder = (field: CaseTextField) => field === 'content' ? t(k('content_placeholder')) : field === 'run_command' ? t(k('command_placeholder')) : ''
const fieldTest = (field: CaseTextField) => field === 'run_command' ? 'command' : field
const openTexts = ref<CaseTextField[]>([]), openKinds = ref<TestEvidenceKind[]>([])
const placed = ref<Record<string, { x: number; y: number; width: number }>>({})
/**
 * Beside the case window, never over it (T 1): the right side, or the left when it has more room, at 420px or
 * narrowed to the room that side has (not under 280px). When neither side has 280px, the case window is moved
 * (and, on a narrow screen, narrowed) so the window fits on its right. Each newly opened one sits a step lower.
 */
function beside(key: string) {
  const g = shell.value?.geometry() ?? { x: geometry('x', 220), y: geometry('y', 130), width: geometry('width', 640), height: geometry('height', 600) }
  const spot = besideSpot(g, window.innerWidth)
  if (spot.moved) shell.value?.setGeometry({ ...g, x: spot.moved.x, width: spot.moved.width })
  const step = (openTexts.value.length + openKinds.value.length) * 28
  placed.value[key] = { x: spot.x, width: spot.width, y: Math.max(8, Math.min(g.y + 40 + step, window.innerHeight - 240)) }
}
function toggleText(field: CaseTextField) {
  if (openTexts.value.includes(field)) { openTexts.value = openTexts.value.filter(item => item !== field); return }
  beside(`text:${field}`); openTexts.value = [...openTexts.value, field]
}
function setText(field: CaseTextField, value: string) { if (draft.value && !locked.value) draft.value[field] = value }
// A manual case has no command: its window closes with the button.
watch(() => draft.value?.check, (check) => { if (check !== 'code') openTexts.value = openTexts.value.filter(item => item !== 'run_command') })
// Another case in this window: the previous case's text and evidence windows close.
watch(() => state.value?.caseId, () => { openTexts.value = []; openKinds.value = [] })

// ── Evidence rows (+ evidence windows) and the remark line ─────────────────────────────────────────
/**
 * The facts of this case's attempt in the view: its newest code run (its start makes a new attempt, its end the exit code),
 * its recorded result (a reset to not run starts the next one), whether that result is stale, and its evidence count.
 * A run event about another case, or a phase of this run, changes none of them, so the listing is not read again.
 */
const evidenceAttempt = computed(() => {
  const v = card.value?.view.value, id = state.value?.caseId
  if (!v || !id) return ''
  const key = testSpecCaseKey(id)
  const run = [v.activeRun, ...v.history].find(item => item?.runKind === 'spec_execution' && (item.selectedCaseIds ?? []).some(c => testSpecCaseKey(c) === key))
  const r = row.value
  return [run?.runId, run?.finishedAt, r?.result, r?.resultAt, r?.stale ? 'stale' : '', r?.evidence.total].map(part => part ?? '').join('|')
})
/** One listing per case and attempt, shared by the three rows and the evidence windows (upload / eligibility / reload as before). */
const evidenceSource = computed(() => {
  const tsId = card.value?.view.value?.tsDocId, caseId = state.value?.caseId
  return !adding.value && tsId && caseId ? { tsId, caseId, flowId: props.target.flowId, revision: evidenceAttempt.value } : null
})
/**
 * This case's code run in flight: ▶'s request, or the live run (the one `reason.run_active` reads) when it selected this
 * case or, with no case named, every case.
 */
const caseRunLive = computed(() => {
  if (runningCase.value) return true
  const v = card.value?.view.value, id = state.value?.caseId
  const live = v && id ? testSpecLiveRun(v) as (TestSpecRunFacts & { selectedCaseIds?: readonly string[] }) | null : null
  if (!live || !id) return false
  const ids = live.selectedCaseIds ?? [], key = testSpecCaseKey(id)
  return !ids.length || ids.some(c => testSpecCaseKey(c) === key)
})
/**
 * The pass line stays empty while this case runs and until the evidence read after the run answers. The new attempt
 * has no exit code until the run ends, so the server's `exit_zero_required` during the run — and that judgment, kept
 * on screen while the list is read again after it — is not this run's answer. Its place stays, so nothing moves.
 */
const passHeld = ref(false)
const evidence = useTestEvidence(() => evidenceSource.value, {
  eligibility: (value) => { passReason.value = value; if (!caseRunLive.value) passHeld.value = false },
  changed: () => { void card.value?.reload() },
  // the same lock as the case's other buttons (the 🔒 badge): an archived Flow's evidence is not added to or deleted.
  locked: () => !!testCardReadOnly(props.target),
})
// Post flush: a run's end has already started the read of its new attempt (the evidence source follows the view). When
// none started (▶ refused, or the run ended with no new attempt), the list is read once so the line shows this run's answer.
watch(caseRunLive, (live) => {
  if (live) { passHeld.value = true; return }
  if (!passHeld.value) return
  if (!evidenceSource.value || evidence.failure.value) passHeld.value = false
  else if (evidence.ready.value && !evidence.busy.value) void evidence.refresh()
}, { immediate: true, flush: 'post' })
function toggleKind(kind: TestEvidenceKind) {
  if (openKinds.value.includes(kind)) { openKinds.value = openKinds.value.filter(item => item !== kind); return }
  beside(`evidence:${kind}`); openKinds.value = [...openKinds.value, kind]
}
/**
 * opened from a list row's 📎 — once this case's evidence is read, every kind with files opens in its
 * evidence window (as its [All N] does). Post flush: a new case's listing has already been reset by then.
 */
watch(() => [state.value?.evidence, state.value?.caseId, evidenceSource.value?.caseId, evidence.ready.value, evidence.failure.value] as const, () => {
  const s = state.value, byKind = evidence.byKind.value
  const kinds = evidenceToOpen({ requested: !!s?.evidence, caseId: s?.caseId ?? null, sourceCaseId: evidenceSource.value?.caseId ?? null,
    ready: evidence.ready.value, failed: !!evidence.failure.value, open: openKinds.value,
    counts: { input: byKind.input.length, log: byKind.log.length, output: byKind.output.length } })
  if (!s || !kinds) return
  s.evidence = false
  for (const kind of kinds) toggleKind(kind)
}, { immediate: true, flush: 'post' })
const remarkTally = computed(() => adding.value || !state.value?.caseId ? { open: 0, resolved: 0 } : card.value?.remarkCounts(state.value.caseId) ?? { open: 0, resolved: 0 })
const remarkLabel = computed(() => remarkTally.value.open || remarkTally.value.resolved ? t(k('remarks_line'), { open: remarkTally.value.open, resolved: remarkTally.value.resolved }) : t(k('remarks_add')))
function openRemarks() { const id = state.value?.caseId; if (id && !adding.value) card.value?.openWindow('remark', id) }

async function commit(deleting: boolean) {
  const c = card.value, d = draft.value, op = deleting ? 'caseDelete' : adding.value ? 'caseAdd' : 'caseSave'
  if (!current() || !c || !d || checking.value || conflict.value || (!deleting && !valid.value) || !c.can(op).enabled) return
  if (!deleting && !adding.value && !caseChanged(d)) return
  commandCode.value = deleting ? null : commandProblem(d)
  if (commandCode.value) return
  checking.value = true
  try {
    // A new case is saved only after my own first time limit is read (or the read failed): see myCaseTimeoutRead.
    while (adding.value && myCaseTimeoutRead) await myCaseTimeoutRead
    await c.reload()
    if (!current() || draft.value !== d || conflict.value || c.test.status.value !== 'ready' || !c.can(op).enabled) return
    if (!d.pin || pinStale.value) return
    const ok = await c.saveCases(d.pin, builderFor(deleting, d), op)
    if (!ok && current() && !deleting) commandCode.value = c.refusal.value?.fieldErrors.find(error => error.field === 'run_command')?.code ?? null
    if (!ok || !current() || state.value?.caseId !== (adding.value ? '__new__' : d.original.case_id)) return
    delete c.drafts[`t2:case:${adding.value ? '__new__' : d.original.case_id}`]
    close()
    notifySaved(t(k(deleting ? 'deleted' : 'saved'), { id: d.original.case_id }))
  } finally { if (current()) checking.value = false }
}
const save = () => commit(false)
const remove = () => { if (confirming.value) return commit(true) }
/** Adopts the latest snapshot explicitly: a new draft (and a new pin) is made from the current view; the old pin is dropped with it. */
function resetDraft() { if (card.value && draft.value) { delete card.value.drafts[`t2:case:${adding.value ? '__new__' : draft.value.original.case_id}`]; confirming.value = false } }
</script>
<style scoped>
/* The card memo window's form: the fields, then the bar at the bottom. */
.case { display: flex; flex-direction: column; gap: 12px; min-height: 100%; color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
label, .field { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 12px; align-items: start; } label > span, .field > span { color: var(--fg2-muted); padding-top: 7px; }
.control { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; } .hint { color: var(--fg2-muted); font-size: 11.5px; }
/* the pass reason line and its link (the output row's ＋ Add): one line — the sentence is cut, the link never wraps. */
.pass-reason { display: flex; flex-wrap: nowrap; align-items: center; gap: 8px; min-width: 0; max-width: 100%; }
.pass-add { flex: none; color: #7fb0ff; white-space: nowrap; cursor: pointer; } .pass-add input { display: none; } .pass-add--off { opacity: 0.5; cursor: default; }
.skip { display: flex; align-items: center; gap: 6px; width: 100%; }
/* a line's fixed place: exactly one line high, empty or full, as wide as the field; what does not fit is cut (tooltip). */
.reason-slot { display: flex; flex: none; align-items: center; align-self: stretch; height: 16px; min-width: 0; overflow: hidden; line-height: 16px; }
.slot-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.result-line > span + span::before { content: ' · '; }
/* a button that shows its request in flight keeps its width: the spinner sits over the hidden label. */
.steady { position: relative; }
.steady :deep(.ui-btn-spinner) { position: absolute; top: 50%; left: 50%; margin: -7px 0 0 -7px; }
.steady.is-loading :deep(.ui-btn-content) { visibility: hidden; }
.mode-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
/* v8 edit buttons: ✎ name ▭ — they open a window; lit (blue) while it is open. */
.openers { display: flex; flex-wrap: wrap; gap: 6px; padding-top: 2px; }
.opener { display: inline-flex; align-items: center; gap: 6px; padding: 4px 8px 4px 10px; border: 1px solid #35507a; border-radius: 6px; background: #15253c; color: #cfe1ff; font: inherit; white-space: nowrap; cursor: pointer; }
.opener:hover, .opener--open { border-color: var(--fg2-accent, #3b82f6); background: #1b3152; }
.pen { color: #7fb0ff; font-size: 12px; }
.window-mark { display: inline-block; width: 13px; height: 11px; border: 1.5px solid #7fb0ff; border-top-width: 3px; border-radius: 2px; box-sizing: border-box; opacity: 0.85; }
.opener--open .window-mark { background: rgba(127, 176, 255, 0.33); }
/* The remark line: one button the width of the field. */
.remark-line { width: 100%; padding: 6px 10px; border: 1px solid var(--fg2-line-strong); border-radius: 8px; background: none; color: var(--fg2-yellow, #d9a441); font: inherit; text-align: left; cursor: pointer; }
.remark-line--none { color: var(--fg2-muted); } .remark-line:disabled { cursor: default; opacity: 0.6; }
/* The write window's heading (SlotWriteWindow): the kind, then the case muted and cut with an ellipsis. */
/* A text window's body: the text fills it, [닫기] under it. */
.text-window { display: flex; flex-direction: column; gap: 8px; height: 100%; min-height: 0; }
.text-window .ui-textarea, .text-window textarea { flex: 1; min-height: 120px; resize: none; }
.mono { font-family: 'JetBrains Mono', ui-monospace, monospace; }
.text-bar { display: flex; flex: none; justify-content: flex-end; padding-top: 8px; border-top: 1px solid var(--fg2-line); }
.heading { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; } .heading-kind { flex: 0 0 auto; }
.heading-case { overflow: hidden; color: var(--fg2-muted); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.lock { flex: none; padding: 0 6px; border: 1px solid var(--fg2-line-strong); border-radius: 999px; color: var(--fg2-muted); font-size: 11.5px; white-space: nowrap; cursor: help; }
.confirm { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; padding: 8px 10px; border: 1px solid #71313d; border-radius: 8px; background: #2a1820; color: #ffc2cc; font-size: 12px; }
.confirm > span { flex: 1; }
.case-bar { display: flex; flex: none; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; margin-top: auto; padding-top: 10px; border-top: 1px solid var(--fg2-line); }
/* [삭제]: a soft red button — the strong red stays with the confirm step (the card memo window's). */
.case-bar .case-delete { border-color: rgba(255, 110, 130, 0.45); background: rgba(225, 75, 96, 0.14); color: #ff9eae; }
.case-bar .case-delete:hover:not(:disabled) { border-color: rgba(255, 130, 150, 0.7); background: rgba(225, 75, 96, 0.24); color: #ffd0d7; }
.errors { color: var(--fg2-status-danger-fg); } .placeholder { color: var(--fg2-muted); }
@media (max-width: 520px) { label, .field { grid-template-columns: 1fr; gap: 4px; } }
</style>
