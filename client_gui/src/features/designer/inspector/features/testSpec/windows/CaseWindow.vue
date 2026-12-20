<template>
  <ModelessShell kind-color="#f0a23a" v-if="card && state && !scenarioMode && draft" ref="shell" :open="state.open" :minimized="state.minimized"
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
        <!-- case window: two tabs. [작업]: title · edit (content · procedure · expected · command, each in its own window) ·
             check (+ ▶ run) · time limit · 실시 · evidence (right under 실시). [검수]: 결과 · remarks. -->
        <div class="case-tabs" role="tablist" data-test="case-tabs">
          <button v-for="name in TABS" :key="name" type="button" role="tab" class="case-tab" :class="{ 'case-tab--on': tab === name }"
            :aria-selected="tab === name" :data-test="`case-tab-${name}`" @click="tab = name">{{ t(k(`tab_${name}`)) }}</button>
        </div>
        <template v-if="tab === 'work'">
        <label><span>{{ t(k('title')) }}</span><Input v-model="draft.title" :disabled="locked" data-test="case-title" /></label>
        <div class="field" role="group" :aria-label="t(k('edit'))"><span>{{ t(k('edit')) }}</span><div class="openers">
          <button v-for="field in editFields" :key="field" type="button" class="opener" :class="{ 'opener--open': openTexts.includes(field) }" :aria-pressed="openTexts.includes(field)"
            :data-test="`case-edit-${fieldTest(field)}`" @click="toggleText(field)"><span class="pen" aria-hidden="true">✎</span>{{ textLabel(field) }}<span class="window-mark" aria-hidden="true" /></button>
        </div></div>
        <div class="field" role="group" :aria-label="t(k('mode'))"><span>{{ t(k('mode')) }}</span><div class="control">
          <span class="mode-line"><InspectorSegment :model-value="shownMode" :options="checkOptions" :disabled="locked" :aria-label="t(k('mode'))" data-test="case-mode" @update:model-value="pickMode" />
            <!-- [▶ 실행] of a saved code case. FlowGate runs the command and attaches the exit summary; the 실시 and the
                 evidence rows are read again when it ends. Off while it runs, or while the command shown is not the saved one. -->
            <Button v-if="draft.check === 'code' && !adding" size="sm" variant="secondary" class="steady" :disabled="!runEnabled" :loading="runningCase" :title="runTitle || t(k('run'))" data-test="case-run" @click="runCase">{{ t(k('run')) }}</Button></span>
          <!-- A reason line is drawn only while it has something to say; a long one is cut with its whole text as the tooltip. -->
          <span v-if="draft.check === 'code' && !adding && runReason && !runningCase" class="reason-slot"><span class="hint slot-text" :title="runReason" data-test="case-run-reason">{{ runReason }}</span></span>
          <!-- Why the command cannot run, and why a run failed: shown as before, now under the check line. -->
          <InspectorReason v-if="draft.check === 'code' && commandCode" tone="danger" :text="commandText" data-test="case-command-error" />
          <InspectorReason v-if="runFailure" tone="danger" :text="runFailure" data-test="case-run-failure" />
        </div></div>
        <!-- a code case's own time limit, right under the check (a manual case runs no command, so it has none).
             [number][unit ▾], 1 to 30 minutes; a value outside is moved to the nearest edge and the line under it says so. -->
        <div v-if="draft.check === 'code'" class="field" role="group" :aria-label="t(k('timeout'))" :title="t(k('timeout_hint'))" data-test="case-timeout-field"><span>{{ t(k('timeout')) }}</span><div class="control">
          <InspectorDurationInput :model-value="draft.timeout_sec" :min="CASE_TIMEOUT.min" :max="CASE_TIMEOUT.max" :disabled="locked" :label="t(k('timeout'))" test-id="case-timeout" @update:model-value="setTimeoutSec" />
        </div></div>
        <!-- 실시: four buttons, and who recorded it. 불량 is recorded at once (no reason); 안함 with its one-line reason, on the 사유 line under it. -->
        <div class="field" role="group" :aria-label="t(k('execution'))"><span>{{ t(k('execution')) }}</span><div class="control">
          <!-- The pressed button shows its request in flight on itself (a spinner in its place); 안함, on its [기록]. -->
          <InspectorSegment :model-value="skipping ? 'skipped' : shownExecution" :options="executionOptions" :disabled="!resultEnabled" :loading="recordingExecution === 'skipped' ? null : recordingExecution" :aria-label="t(k('execution'))" data-test="case-execution" @update:model-value="pickExecution" />
          <span v-if="!adding && resultLine" class="reason-slot" data-test="case-result-line"><span class="hint slot-text result-line" :title="resultLine">
            <span v-if="resultBy" data-test="case-result-by">{{ resultBy }}</span>
            <span v-if="row?.stale" data-test="case-result-stale">{{ staleWords }}</span></span></span>
          <span v-if="resultReason" class="reason-slot"><span class="hint slot-text" :title="resultReason" data-test="case-result-reason">{{ resultReason }}</span></span>
          <InspectorReason v-if="resultFailure" tone="danger" :text="resultFailure" data-test="case-result-failure" />
        </div></div>
        <!-- 사유: 안함's own line under 실시 — its input with [기록] [취소] while it is written, then its whole text, wrapped. -->
        <div v-if="skipping || skipShown" class="field" role="group" :aria-label="t(k('skip_reason'))" data-test="case-skip-field"><span>{{ t(k('skip_reason')) }}</span><div class="control">
          <span v-if="skipping" class="skip"><Input v-model="skipReason" class="skip-input" :placeholder="t(k('skip_reason_placeholder'))" data-test="case-skip-reason" @keydown.enter.prevent="recordSkip" />
            <Button size="sm" variant="primary" class="steady" :disabled="!skipReason.trim() || !resultEnabled" :loading="recordingExecution === 'skipped'" data-test="case-skip-submit" @click="recordSkip">{{ t(k('record')) }}</Button>
            <Button size="sm" variant="secondary" data-test="case-skip-cancel" @click="skipping = false">{{ t(k('cancel')) }}</Button></span>
          <p v-else class="skip-text" data-test="case-skip-shown">{{ skipShown }}</p>
        </div></div>
        <div v-if="evidenceSource" class="field" role="group" :aria-label="t(k('evidence'))"><span>{{ t(k('evidence')) }}</span>
          <EvidenceRows :evidence="evidence" :open="openKinds" @toggle="toggleKind" /></div>
        </template>
        <template v-else>
        <!-- 결과: the review's judgement. 불합격 names its finding in one line; who judged and when under it. -->
        <div class="field" role="group" :aria-label="t(k('review'))"><span>{{ t(k('review')) }}</span><div class="control">
          <InspectorSegment :model-value="failing ? 'fail' : shownReview" :options="reviewOptions" :disabled="!reviewEnabled" :loading="reviewing === 'pass' ? 'pass' : null" :aria-label="t(k('review'))" data-test="case-review" @update:model-value="pickReview" />
          <span v-if="reviewLine" class="reason-slot" data-test="case-review-line"><span class="hint slot-text" :title="row?.reviewNote || reviewLine">{{ reviewLine }}</span></span>
          <span v-if="failing" class="skip"><Input v-model="failNote" :placeholder="t(k('review_note_placeholder'))" data-test="case-review-note" @keydown.enter.prevent="recordFail" />
            <Button size="sm" variant="primary" class="steady" :disabled="!failNote.trim() || !reviewEnabled" :loading="reviewing === 'fail'" data-test="case-review-submit" @click="recordFail">{{ t(k('record')) }}</Button>
            <Button size="sm" variant="secondary" data-test="case-review-cancel" @click="failing = false">{{ t(k('cancel')) }}</Button></span>
          <InspectorReason v-if="reviewFailure" tone="danger" :text="reviewFailure" data-test="case-review-failure" />
        </div></div>
        <!-- Remarks: one line only. It opens the modeless remark window beside this one. -->
        <div class="field" role="group" :aria-label="t(k('remarks'))"><span>{{ t(k('remarks')) }}</span><div class="control">
          <button type="button" class="remark-line" :class="{ 'remark-line--none': !remarkTally.open && !remarkTally.resolved }" :disabled="adding" data-test="case-remarks" @click="openRemarks">{{ remarkLabel }}</button>
        </div></div>
        </template>
      </template>
      <template v-if="conflict"><InspectorReason tone="danger" :text="t(k('conflict'))" data-test="case-conflict" /><Button size="sm" variant="secondary" data-test="case-reload" @click="resetDraft">{{ t(k('reload')) }}</Button></template>
      <InspectorReason v-if="!conflict && saveReason" :text="saveReason" />
      <template v-if="refusal && !conflict && (!commandCode || otherErrors.length)"><InspectorReason tone="danger" :text="refusalText" data-test="case-refusal" /><ul class="errors"><li v-for="(error, i) in otherErrors" :key="i">{{ error.caseId }} · {{ error.field }} · {{ error.message }}</li></ul></template>
      <!-- the delete confirmation belongs to the [작업] tab, as [삭제] does: another tab closes it (see the tab watch). -->
      <div v-if="confirming && tab === 'work'" class="confirm" role="group" data-test="case-delete-confirm"><span>{{ t(k('delete_confirm'), { id: draft.original.case_id }) }}</span>
        <Button size="sm" variant="secondary" @click="confirming = false">{{ t(k('cancel')) }}</Button>
        <Button size="sm" variant="danger" :disabled="conflict || !card.can('caseDelete').enabled" :title="deleteReason" data-test="case-delete-submit" @click="remove">{{ t(k('delete')) }}</Button>
      </div>
      <!-- Existing card footer: [삭제] · [저장] · [닫기]. Unimplemented actions stay hidden. -->
      <div class="case-bar">
        <Button v-if="!adding && tab === 'work'" size="sm" variant="secondary" class="case-delete" :disabled="!card.can('caseDelete').enabled || conflict || confirming" :title="deleteReason" data-test="case-delete" @click="confirming = true">{{ t(k('delete')) }}</Button>
        <Button v-if="testCardReadOnly(target) !== 'archived'" size="sm" variant="primary" :disabled="!valid || locked || unchanged || conflict || checking" :loading="checking" :title="saveTitle || (unchanged ? unchangedWords : '')" data-test="case-save" @click="save">{{ t(k('save')) }}</Button>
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
  <ModelessShell kind-color="#f0a23a" v-else-if="card && state && scenarioMode && sc.draft" ref="shell" :open="state.open" :minimized="state.minimized"
    :title="`${t(k('name'))} · ${sc.caseLabel}`" :initial-x="geometry('x', 220)" :initial-y="geometry('y', 130)" :initial-width="geometry('width', 640)" :initial-height="geometry('height', 600)"
    :close-on-escape="false" @update:minimized="state.minimized = $event" @close="close">
    <!-- the kind, then — muted, as the write window names its card — which case: its number and title once. -->
    <template #header><span class="heading" data-test="case-heading"><span class="heading-kind">{{ t(k('name')) }}</span><span class="heading-case" :title="sc.caseLabel" data-test="case-window-id">{{ sc.caseLabel }}</span>
      <!-- A read-only view is one badge on the heading line; why is its tooltip. -->
      <span v-if="sc.lockNote" class="lock" :title="sc.lockNote" data-test="case-readonly">🔒 {{ t(k('read_only')) }}</span></span></template>
    <div class="case" data-test="case-window">
      <InspectorPaneState v-if="sc.cases.status.value === 'error'" state="error" retryable @retry="sc.cases.load()" />
        <!-- case window: two tabs. [작업]: title · edit (content · procedure · expected · command, each in its own window) ·
             check (+ ▶ run) · time limit · 실시 · evidence (right under 실시). [검수]: 결과 · remarks. -->
        <div class="case-tabs" role="tablist" data-test="case-tabs">
          <button v-for="name in sc.TABS" :key="name" type="button" role="tab" class="case-tab" :class="{ 'case-tab--on': sc.tab === name }"
            :aria-selected="sc.tab === name" :data-test="`case-tab-${name}`" @click="sc.tab = name">{{ t(k(`tab_${name}`)) }}</button>
        </div>
        <template v-if="sc.tab === 'work'">
        <label><span>{{ t(k('title')) }}</span><Input v-model="sc.draft.title" :disabled="sc.locked" data-test="case-title" /></label>
        <div class="field" role="group" :aria-label="t(k('edit'))"><span>{{ t(k('edit')) }}</span><div class="openers">
          <button v-for="field in sc.editFields" :key="field" type="button" class="opener" :class="{ 'opener--open': sc.openTexts.includes(field) }" :aria-pressed="sc.openTexts.includes(field)"
            :data-test="`case-edit-${sc.fieldTest(field)}`" @click="sc.toggleText(field)"><span class="pen" aria-hidden="true">✎</span>{{ sc.textLabel(field) }}<span class="window-mark" aria-hidden="true" /></button>
        </div></div>
        <div class="field" role="group" :aria-label="t(k('mode'))"><span>{{ t(k('mode')) }}</span><div class="control">
          <span class="mode-line"><InspectorSegment :model-value="sc.shownMode" :options="sc.checkOptions" :disabled="sc.locked" :aria-label="t(k('mode'))" data-test="case-mode" @update:model-value="sc.pickMode" />
            <!-- [▶ 실행] of a saved code case: the server runs the command; the 실시 and the evidence rows are read again while it runs.
                 Off while it runs, or while the check, command or time limit shown is not the saved one. -->
            <Button v-if="sc.draft.checkMethod === 'code' && !sc.adding" size="sm" variant="secondary" class="steady" :disabled="!sc.runEnabled" :loading="sc.runningCase" :title="sc.runTitle || t(k('run'))" data-test="case-run" @click="sc.runCase">{{ t(k('run')) }}</Button></span>
          <!-- A reason line is drawn only while it has something to say; a long one is cut with its whole text as the tooltip. -->
          <span v-if="sc.draft.checkMethod === 'code' && !sc.adding && sc.runReason && !sc.runningCase" class="reason-slot"><span class="hint slot-text" :title="sc.runReason" data-test="case-run-reason">{{ sc.runReason }}</span></span>
          <InspectorReason v-if="sc.draft.checkMethod === 'code' && sc.commandCode" tone="danger" :text="sc.commandText" data-test="case-command-error" />
          <InspectorReason v-if="sc.runFailure" tone="danger" :text="sc.runFailure" data-test="case-run-failure" />
        </div></div>
        <!-- a code case's own time limit, right under the check (a manual case runs no command, so it has none).
             [number][unit ▾], 1 to 30 minutes; a value outside is moved to the nearest edge and the line under it says so. -->
        <div v-if="sc.draft.checkMethod === 'code'" class="field" role="group" :aria-label="t(k('timeout'))" :title="t(k('timeout_hint'))" data-test="case-timeout-field"><span>{{ t(k('timeout')) }}</span><div class="control">
          <InspectorDurationInput :model-value="sc.shownTimeout" :min="CASE_TIMEOUT.min" :max="CASE_TIMEOUT.max" :disabled="sc.locked" :label="t(k('timeout'))" test-id="case-timeout" @update:model-value="sc.setTimeoutSec" />
        </div></div>
        <!-- 실시: four buttons, and who recorded it. 불량 is recorded at once; 안함 with its one-line reason, on the 사유 line under it. -->
        <div class="field" role="group" :aria-label="t(k('execution'))"><span>{{ t(k('execution')) }}</span><div class="control">
          <!-- The pressed button shows its request in flight on itself (a spinner in its place); 안함, on its [기록]. -->
          <InspectorSegment :model-value="sc.skipping ? 'skipped' : sc.shownExecution" :options="sc.executionOptions" :disabled="!sc.resultEnabled" :loading="sc.recordingExecution === 'skipped' ? null : sc.recordingExecution" :aria-label="t(k('execution'))" data-test="case-execution" @update:model-value="sc.pickExecution" />
          <span v-if="!sc.adding && sc.resultLine" class="reason-slot" data-test="case-result-line"><span class="hint slot-text result-line" :title="sc.resultLine">
            <span v-if="sc.runningWords" data-test="case-result-running">{{ sc.runningWords }}</span>
            <span v-if="sc.resultBy" data-test="case-result-by">{{ sc.resultBy }}</span></span></span>
          <span v-if="sc.resultReason" class="reason-slot"><span class="hint slot-text" :title="sc.resultReason" data-test="case-result-reason">{{ sc.resultReason }}</span></span>
          <InspectorReason v-if="sc.resultFailure" tone="danger" :text="sc.resultFailure" data-test="case-result-failure" />
        </div></div>
        <!-- 사유: 안함's own line under 실시 — its input with [기록] [취소] while it is written, then its whole text, wrapped. -->
        <div v-if="sc.skipping || sc.skipShown" class="field" role="group" :aria-label="t(k('skip_reason'))" data-test="case-skip-field"><span>{{ t(k('skip_reason')) }}</span><div class="control">
          <span v-if="sc.skipping" class="skip"><Input v-model="sc.skipReason" class="skip-input" :placeholder="t(k('skip_reason_placeholder'))" data-test="case-skip-reason" @keydown.enter.prevent="sc.recordSkip" />
            <Button size="sm" variant="primary" class="steady" :disabled="!sc.skipReason.trim() || !sc.resultEnabled" :loading="sc.recordingExecution === 'skipped'" data-test="case-skip-submit" @click="sc.recordSkip">{{ t(k('record')) }}</Button>
            <Button size="sm" variant="secondary" data-test="case-skip-cancel" @click="sc.skipping = false">{{ t(k('cancel')) }}</Button></span>
          <p v-else class="skip-text" data-test="case-skip-shown">{{ sc.skipShown }}</p>
        </div></div>
        <div v-if="sc.evidenceSource" class="field" role="group" :aria-label="t(k('evidence'))"><span>{{ t(k('evidence')) }}</span>
          <EvidenceRows :evidence="sc.evidence" :open="sc.openKinds" @toggle="sc.toggleKind" /></div>
        </template>
        <template v-else>
        <!-- 결과: the review's judgement. 불합격 names its finding in one line; who judged and when under it. -->
        <div class="field" role="group" :aria-label="t(k('review'))"><span>{{ t(k('review')) }}</span><div class="control">
          <InspectorSegment :model-value="sc.failing ? 'fail' : sc.shownReview" :options="sc.reviewOptions" :disabled="!sc.reviewEnabled" :loading="sc.reviewing === 'pass' ? 'pass' : null" :aria-label="t(k('review'))" data-test="case-review" @update:model-value="sc.pickReview" />
          <span v-if="sc.reviewLine" class="reason-slot" data-test="case-review-line"><span class="hint slot-text" :title="sc.reviewLine">{{ sc.reviewLine }}</span></span>
          <!-- the case's earlier review records (the scenario API's review history), newest first: verdict · one-line reason · who · when. -->
          <ul v-if="sc.reviewHistory.length" class="review-history" :aria-label="t(k('review'))" data-test="case-review-history">
            <li v-for="entry in sc.reviewHistory" :key="entry.id" class="hint slot-text" :title="entry.words" data-test="case-review-record">{{ entry.words }}</li>
          </ul>
          <span v-if="sc.failing" class="skip"><Input v-model="sc.failNote" :placeholder="t(k('review_note_placeholder'))" data-test="case-review-note" @keydown.enter.prevent="sc.recordFail" />
            <Button size="sm" variant="primary" class="steady" :disabled="!sc.failNote.trim() || !sc.reviewEnabled" :loading="sc.reviewing === 'fail'" data-test="case-review-submit" @click="sc.recordFail">{{ t(k('record')) }}</Button>
            <Button size="sm" variant="secondary" data-test="case-review-cancel" @click="sc.failing = false">{{ t(k('cancel')) }}</Button></span>
          <InspectorReason v-if="sc.reviewFailure" tone="danger" :text="sc.reviewFailure" data-test="case-review-failure" />
        </div></div>
        <!-- Remarks: one line only. It opens the modeless remark window beside this one. -->
        <div class="field" role="group" :aria-label="t(k('remarks'))"><span>{{ t(k('remarks')) }}</span><div class="control">
          <button type="button" class="remark-line" :class="{ 'remark-line--none': !sc.remarkTally.open && !sc.remarkTally.resolved }" :disabled="sc.adding" data-test="case-remarks" @click="sc.openRemarks">{{ sc.remarkLabel }}</button>
        </div></div>
        </template>
      <template v-if="sc.conflict"><InspectorReason tone="danger" :text="t(k('conflict'))" data-test="case-conflict" /><Button size="sm" variant="secondary" data-test="case-reload" @click="sc.resetDraft">{{ t(k('reload')) }}</Button></template>
      <InspectorReason v-if="!sc.conflict && sc.saveReason" :text="sc.saveReason" />
      <InspectorReason v-if="sc.saveFailure && !sc.conflict" tone="danger" :text="sc.saveFailure" data-test="case-refusal" />
      <!-- the delete confirmation belongs to the [작업] tab, as [삭제] does: another tab closes it (see the tab watch). -->
      <div v-if="sc.confirming && sc.tab === 'work'" class="confirm" role="group" data-test="case-delete-confirm"><span>{{ t(k('delete_confirm'), { id: sc.item?.caseLabel ?? '' }) }}</span>
        <Button size="sm" variant="secondary" @click="sc.confirming = false">{{ t(k('cancel')) }}</Button>
        <Button size="sm" variant="danger" :disabled="sc.conflict || !sc.writable" data-test="case-delete-submit" @click="sc.remove">{{ t(k('delete')) }}</Button>
      </div>
      <!-- Existing card footer: [삭제] · [저장] · [닫기]. -->
      <div class="case-bar">
        <Button v-if="!sc.adding && sc.tab === 'work'" size="sm" variant="secondary" class="case-delete" :disabled="!sc.writable || sc.locked || sc.conflict || sc.confirming" data-test="case-delete" @click="sc.confirming = true">{{ t(k('delete')) }}</Button>
        <Button v-if="testCardReadOnly(target) !== 'archived'" size="sm" variant="primary" :disabled="!sc.valid || sc.locked || sc.unchanged || sc.conflict || sc.checking || !sc.writable" :loading="sc.checking" :title="sc.saveTitle || (sc.unchanged ? unchangedWords : '')" data-test="case-save" @click="sc.save">{{ t(k('save')) }}</Button>
        <Button size="sm" variant="secondary" data-test="case-close" @click="close">{{ t(k('close')) }}</Button>
      </div>
      <!-- The text and evidence windows of this case: modeless, beside the case window, any number at once. -->
      <template v-if="!state.minimized && state.caseId">
        <!-- A text window: the item's name as its title, several lines; it writes the case draft and [저장] here saves it. -->
        <ModelessShell v-for="field in sc.openTexts" :key="`text:${field}`" kind-color="#3b82f6" :open="true" :title="`${sc.textLabel(field)} · ${sc.caseLabel}`"
          :initial-x="sc.placed[`text:${field}`]?.x ?? 0" :initial-y="sc.placed[`text:${field}`]?.y ?? 0" :initial-width="sc.placed[`text:${field}`]?.width ?? 420" :initial-height="320" :close-on-escape="false" @close="sc.toggleText(field)">
          <template #header><span class="heading" :data-test="`case-text-window-${sc.fieldTest(field)}`"><span class="heading-kind">{{ sc.textLabel(field) }}</span><span class="heading-case">{{ sc.caseLabel }}</span></span></template>
          <div class="text-window">
            <Textarea :model-value="sc.draft[field]" :rows="10" :class="{ mono: field === 'runCommand' }" :placeholder="sc.textPlaceholder(field)" :disabled="sc.locked"
              :data-test="`case-${sc.fieldTest(field)}`" @update:model-value="sc.setText(field, $event)" />
            <div class="text-bar"><Button size="sm" variant="secondary" :data-test="`case-text-close-${sc.fieldTest(field)}`" @click="sc.toggleText(field)">{{ t(k('close')) }}</Button></div>
          </div>
        </ModelessShell>
        <template v-if="sc.evidenceSource">
          <EvidenceWindow v-for="kind in sc.openKinds" :key="`evidence:${kind}`" :evidence="sc.evidence" :kind="kind" :case-id="sc.caseLabel"
            :x="sc.placed[`evidence:${kind}`]?.x ?? 0" :y="sc.placed[`evidence:${kind}`]?.y ?? 0" :width="sc.placed[`evidence:${kind}`]?.width ?? 420" @close="sc.toggleKind(kind)" />
        </template>
      </template>
    </div>
  </ModelessShell>
</template>
<script setup lang="ts">
import { computed, markRaw, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import { testSpecCaseKey, testSpecCasePayload, testSpecExecutionOf, type TestCaseExecution, type TestCaseReviewResult, type TestEvidenceKind, type TestScenarioResultEntry, type TestScenarioReview } from '@/features/document'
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
import { besideSpot, caseChanged, caseDraft, evidenceToOpen, executionEntry, newCaseDraft, addedCase, mergeCase, pinMatches, runChanged, scenarioSnapshot, sessionDraft, syncNewCaseTimeout, timeoutChanged, useScenarioWindow, notifySaved, CASE_TIMEOUT, type CaseDraft } from './scenarioWindowModel'
import {
  isScenarioCaseId, nextScenarioCaseLabel, scenarioCaseChanges, scenarioCaseDraft, scenarioCaseTimeout, scenarioExecution, scenarioReviewResult, scenarioRunChanged, scenarioShownRun,
  useScenarioCases, useScenarioEvidence, NEW_SCENARIO_CASE, type ScenarioCaseDraft,
} from './scenarioWindowModel'
const props = defineProps<{ target: InspectorTarget }>()
const { t, locale } = useI18n()
const k = (key: string) => `gui.inspector.testSpec.window.case.${key}`
const { card, shell, state, close, current, geometry } = useScenarioWindow(() => props.target, 'case')
/**
 * A scenario case (the scenario window's `tc_` ids and its new case) is read and written through the scenario API only (`sc`
 * below); a case of the document era (opened from the report window by its `TC-1` id) keeps the document's API as it was.
 */
const scenarioMode = computed(() => isScenarioCaseId(state.value?.caseId))
const confirming = ref(false), checking = ref(false)
const adding = computed(() => state.value?.caseId === '__new__')
/**
 * a new code case's first time limit is the card's ⚙ time per verification (`verify_run_sec`), the limit a case without
 * its own runs with. It is shown, not written: the case is saved without `timeout_sec` unless it was changed here, so it
 * keeps following the card's value. A new case drawn before the card's settings are read takes the value once it is read,
 * while its time limit is untouched.
 */
const cardCaseTimeout = computed(() => card.value?.settings.durationShown('verify_run_sec') ?? null)
const draft = computed(() => {
  if (scenarioMode.value) return null
  const c = card.value, item = c?.cases.value.find(item => item.caseId === state.value?.caseId)
  if (c && adding.value) return sessionDraft<CaseDraft>(c.drafts, 't2:case:__new__', () => newCaseDraft(c.cases.value, c.view.value?.details?.title ?? null, c.view.value?.tsDocId ?? null, cardCaseTimeout.value))
  return c && item ? sessionDraft<CaseDraft>(c.drafts, `t2:case:${item.caseId}`, () => caseDraft(item, c.cases.value, c.view.value?.details?.title ?? null, c.view.value?.tsDocId ?? null, c.view.value?.caseTimeouts?.[item.caseId] ?? null)) : null
})
watch([cardCaseTimeout, () => (adding.value ? draft.value : null)] as const, ([seconds, d]) => { if (d) syncNewCaseTimeout(d, seconds) }, { immediate: true })
/** Which case the window edits: its id and, once written, its title. */
const caseLabel = computed(() => [draft.value?.original.case_id, draft.value?.original.title?.trim()].filter(Boolean).join(' · '))
// Loading, failed and partial reads cannot prove that the target disappeared.
watch(() => [card.value?.test.status.value, card.value?.view.value, card.value?.writing.value,
  card.value?.busy.value, state.value?.open, state.value?.caseId] as const, () => {
  const c = card.value, id = state.value?.caseId
  if (scenarioMode.value || adding.value || !c || !state.value?.open || !id || c.test.status.value !== 'ready' || c.writing.value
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

// ── 실시: not run / done / broken / skipped ─────────────────────────────────────────────────────────────
const row = computed(() => card.value?.scenarioRows.value.find(item => item.caseId === state.value?.caseId) ?? null)
/** 실시 of the case: the case reviews' word, else read from its recorded result. */
const shownExecution = computed<TestCaseExecution>(() => row.value ? row.value.execution ?? testSpecExecutionOf(row.value.result, row.value.skipReason) : 'not_run')
/**
 * The four 실시 buttons (executionEntry): 실시 is stored as a pass, 미실시 as not run, 불량 as the stored BLOCKED verdict
 * without a reason (a case that could not run or broke off), 안함 as a skip with its one-line reason.
 */
const executionOptions = computed(() => (['not_run', 'done', 'broken', 'skipped'] as const).map(value => ({ value, label: t(k(`execution_${value}`)) })))
const resultAvailability = computed(() => adding.value || !state.value?.caseId ? { enabled: false, reason: 'guard.save_first' } : card.value?.can('resultEntry', state.value.caseId) ?? { enabled: false, reason: 'reason.busy' })
const resultEnabled = computed(() => resultAvailability.value.enabled && !recording.value)
/**
 * Why the 실시 buttons are off — said once: when a code case's ▶ line already says the same sentence (a live run
 * holds ▶ and the 실시 alike with `reason.run_active`), it is said there only. A manual case has no ▶ line, so it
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
 * Who recorded the 실시, as recorded: "Human · Name · Timestamp" with `result_by.name`, else "Human · Timestamp".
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
/** A recorded 안함's reason, whole: the 사유 line under 실시 shows it (not the 실시 line). */
const skipShown = computed(() => !skipping.value && shownExecution.value === 'skipped' && row.value?.skipReason ? row.value.skipReason : '')
/** The one 실시 line (who, the previous-source tag): its whole text is the tooltip when it is cut. */
const resultLine = computed(() => [resultBy.value, staleWords.value].filter(Boolean).join(' · '))
/** The 실시 whose request is in flight (its button shows it; 안함 on its [기록]), or null; one request at a time. */
const recordingExecution = ref<TestCaseExecution | null>(null)
const recording = computed(() => recordingExecution.value !== null)
watch(() => state.value?.caseId, () => { confirming.value = false; skipping.value = false; skipReason.value = ''; resultFailure.value = '' })
async function record(execution: TestCaseExecution, reasonText = '') {
  const c = card.value, id = state.value?.caseId
  if (!current() || !c || !id || adding.value || recording.value || !c.can('resultEntry', id).enabled) return
  recordingExecution.value = execution; resultFailure.value = ''
  try {
    const ok = await c.enterResult(executionEntry(id, execution, reasonText))
    if (!current()) return
    if (ok) { skipping.value = false; skipReason.value = '' }
    else { const key = c.test.failure.value?.key; resultFailure.value = key ? t(`gui.inspector.testSpec.${key}`) : t(k('result_failed')) }
  } finally { if (current()) recordingExecution.value = null }
}
/** 안함 is recorded with its one-line reason; 미실시, 실시 and 불량 at once. */
function pickExecution(value: string) {
  if (value === 'skipped') { skipping.value = true; return }
  skipping.value = false
  if (value === 'not_run' || value === 'done' || value === 'broken') void record(value)
}
function recordSkip() { if (skipReason.value.trim()) void record('skipped', skipReason.value.trim()) }

// ── 결과 (the review's judgement): not run / pass / fail ──────────────────────────────────────────────────────
/** The window's two tabs: [작업] (the case and its 실시 · evidence) and [검수] (its 결과 and remarks). */
const TABS = ['work', 'review'] as const
const tab = ref<typeof TABS[number]>('work')
watch(() => state.value?.caseId, () => { tab.value = 'work'; failing.value = false; failNote.value = ''; reviewFailure.value = '' })
// [삭제] and its confirmation are the [작업] tab's: leaving the tab drops an open confirmation (and a 안함 being written).
watch(tab, (now) => { if (now !== 'work') { confirming.value = false; skipping.value = false } })
/** the case reviews are this view's (testCardSession reviewsState): until then no 결과 is selected and none is recorded. */
const reviewsReady = computed(() => card.value?.reviewsState.value === 'ready')
const shownReview = computed<TestCaseReviewResult | ''>(() => reviewsReady.value ? row.value?.reviewResult ?? 'not_run' : '')
const failing = ref(false), failNote = ref(''), reviewFailure = ref(''), reviewing = ref<'pass' | 'fail' | null>(null)
const reviewAvailability = computed(() => adding.value || !state.value?.caseId ? { enabled: false, reason: 'guard.save_first' } : card.value?.can('caseReview', state.value.caseId) ?? { enabled: false, reason: 'reason.busy' })
const reviewEnabled = computed(() => reviewAvailability.value.enabled && reviewing.value === null && reviewsReady.value)
/**
 * 미실시 is what a case not judged yet shows; it is never pressed. 합격 is for a case carried out (실시 or 안함): the
 * server never passes a case not run or broken.
 */
const reviewOptions = computed(() => (['not_run', 'pass', 'fail'] as const).map(value => ({ value, label: t(k(`review_${value}`)),
  disabled: value === 'not_run' || (value === 'pass' && shownExecution.value !== 'done' && shownExecution.value !== 'skipped') })))
/** Who judged and when ("reviewer · time"); its finding is the tooltip. */
const reviewLine = computed(() => {
  if (!reviewsReady.value && !adding.value) return t(`gui.document_window.test.scenario.${card.value?.reviewsState.value === 'error' ? 'reviews_error' : 'reviews_loading'}`)
  return shownReview.value === 'not_run' || shownReview.value === '' ? '' : [personName(row.value?.reviewedBy ?? '') || row.value?.reviewedBy, row.value?.reviewedAt ? documentHistoryWhen(row.value.reviewedAt) : null].filter(Boolean).join(' · ')
})
async function review(result: 'pass' | 'fail', note = '') {
  const c = card.value, id = state.value?.caseId
  if (!current() || !c || !id || !reviewEnabled.value) return
  reviewing.value = result; reviewFailure.value = ''
  try {
    const answer = await c.reviewCase(id, result, note)
    if (!current()) return
    if (answer.ok) { failing.value = false; failNote.value = '' }
    else reviewFailure.value = t(k('review_failed'))
  } finally { if (current()) reviewing.value = null }
}
/** 불합격 names its finding in one line; 합격 is recorded at once. */
function pickReview(value: string) {
  if (value === 'fail') { failing.value = true; return }
  failing.value = false
  if (value === 'pass') void review('pass')
}
function recordFail() { if (failNote.value.trim()) void review('fail', failNote.value.trim()) }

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
  return !scenarioMode.value && !adding.value && tsId && caseId ? { tsId, caseId, flowId: props.target.flowId, revision: evidenceAttempt.value } : null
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
/** Set while this case runs: once it ends, the evidence list is read again unless the read of the new attempt already answered. */
const passHeld = ref(false)
const evidence = useTestEvidence(() => evidenceSource.value, {
  eligibility: () => { if (!caseRunLive.value) passHeld.value = false },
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
const remarkTally = computed(() => scenarioMode.value || adding.value || !state.value?.caseId ? { open: 0, resolved: 0 } : card.value?.remarkCounts(state.value.caseId) ?? { open: 0, resolved: 0 })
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
const remove = () => { if (confirming.value && tab.value === 'work') return commit(true) }
/** Adopts the latest snapshot explicitly: a new draft (and a new pin) is made from the current view; the old pin is dropped with it. */
function resetDraft() { if (card.value && draft.value) { delete card.value.drafts[`t2:case:${adding.value ? '__new__' : draft.value.original.case_id}`]; confirming.value = false } }

// ── a scenario case: the same window over the scenario API (the scenario window's cases, shared with it) ──────────────
function scenarioCaseWindow() {
  const cases = markRaw(useScenarioCases(() => props.target))
  watch(() => !!state.value?.open && scenarioMode.value, (due) => { if (due) void cases.load() }, { immediate: true })
  const confirming = ref(false), checking = ref(false)
  const adding = computed(() => state.value?.caseId === NEW_SCENARIO_CASE)
  /** The case this window shows, as the scenario reads it now (none for a new case). */
  const item = computed(() => adding.value || !scenarioMode.value ? null : cases.view.value?.cases.find(row => row.caseId === state.value?.caseId) ?? null)
  const runs = computed(() => (item.value ? cases.runs.value[item.value.caseId] ?? [] : []))
  const writable = computed(() => !cases.readOnly.value && !cases.busy.value)
  /**
   * a code case without a time limit of its own runs with the card's ⚙ time per verification (`verify_run_sec`): shown, not
   * written. The case is saved without `timeout_sec` unless it was changed here, so it keeps following the card's value.
   */
  const cardCaseTimeout = computed(() => card.value?.settings.durationShown('verify_run_sec') ?? null)
  /** The case being written: its fields as read and the definition version they were read at. */
  const draft = computed(() => {
    const c = card.value
    if (!scenarioMode.value) return null
    if (c && adding.value) return sessionDraft<ScenarioCaseDraft>(c.drafts, `t2:case:${NEW_SCENARIO_CASE}`, () => scenarioCaseDraft(null))
    const found = item.value
    return c && found ? sessionDraft<ScenarioCaseDraft>(c.drafts, `t2:case:${found.caseId}`, () => scenarioCaseDraft(found)) : null
  })
  /** Which case the window edits: its number and, once written, its title (a new case: the number it is to take). */
  const caseLabel = computed(() => adding.value
    ? nextScenarioCaseLabel((cases.view.value?.cases ?? []).map(row => row.caseLabel))
    : [item.value?.caseLabel, item.value?.title.trim()].filter(Boolean).join(' · '))
  /** Set while this window removes its own case: its [삭제] closes the window and says so, not the 「missing」 line. */
  let removing = false
  // A case no longer in the scenario (removed elsewhere) closes its window; a read in flight or failed proves nothing.
  watch(() => [cases.status.value, cases.view.value, cases.busy.value, state.value?.open, state.value?.caseId] as const, () => {
    const id = state.value?.caseId
    if (!scenarioMode.value || adding.value || !state.value?.open || !id || cases.status.value !== 'ready' || removing || item.value) return
    close()
    notifySaved(t(k('missing'), { id }), 'info')
  }, { immediate: true, flush: 'sync' })
  /** The case changed since the draft was read (another window, an AI): a conflict, never a silent rebase. */
  const conflict = computed(() => !adding.value && !!item.value && !!draft.value && draft.value.version !== item.value.definitionVersion)
  // What a case must carry: its title, procedure and expected result; the check is always set.
  const valid = computed(() => !!draft.value && (['title', 'procedure', 'expected'] as const).every(field => !!draft.value![field].trim()))
  const locked = computed(() => cases.readOnly.value || (!adding.value && item.value?.state !== 'active'))
  /** An existing case with nothing changed: [저장] is off (a save would only raise the definition for nothing). */
  const unchanged = computed(() => !adding.value && !!draft.value && !!item.value && !Object.keys(scenarioCaseChanges(draft.value)).length)
  const unchangedWords = computed(() => { const lang = locale.value.split('-')[0]; return lang === 'ko' ? '바꾼 내용이 없습니다' : lang === 'ja' ? '変更がありません' : 'Nothing has changed' })
  /** a read-only view says so once — a 🔒 badge on the heading line, its reason as the tooltip. */
  const readOnlyNote = computed(() => {
    const why = testCardReadOnly(props.target)
    return !why ? '' : why === 'revision' ? t(k('read_only_revision')) : t(`gui.inspector.testSpec.reason.read_only_${why}`)
  })
  const lockNote = readOnlyNote
  const saveTitle = computed(() => conflict.value ? t(k('conflict')) : !valid.value ? t(k('required_fields')) : '')
  const saveReason = computed(() => (conflict.value || !valid.value ? saveTitle.value : ''))
  const failureWords = () => { const f = cases.failure.value; return f ? [t(`gui.inspector.testSpec.${f.key}`), f.code].filter(Boolean).join(' · ') : '' }
  const saveFailure = ref('')
  // Why the command cannot run: a code case is saved with its command (the server judges it when it runs).
  const commandCode = ref<string | null>(null)
  const commandText = computed(() => t(`gui.inspector.testSpec.reason.${commandCode.value ?? 'command_missing'}`))
  watch(() => [draft.value?.runCommand, draft.value?.checkMethod, state.value?.caseId], () => { commandCode.value = null })
  // The checks: Run code / AI check / Human confirmation (an external check keeps its own word).
  type CaseMode = 'code' | 'ai' | 'human' | 'external'
  const shownMode = computed<CaseMode>(() => draft.value?.checkMethod === 'code' ? 'code' : draft.value?.checker === 'ai' ? 'ai' : draft.value?.checker === 'external' ? 'external' : 'human')
  const checkOptions = computed(() => [
    { value: 'code', label: t(k('code')) }, { value: 'ai', label: t(k('ai')) }, { value: 'human', label: t(k('human')) },
    ...(shownMode.value === 'external' ? [{ value: 'external', label: t(k('external')) }] : []),
  ])
  function pickMode(value: string) {
    const d = draft.value
    if (!d || locked.value) return
    if (value === 'code') { d.checkMethod = 'code'; return }
    if (value === 'ai' || value === 'human' || value === 'external') { d.checkMethod = 'manual'; d.checker = value }
  }

  // ── 실시: not run / done / broken / skipped ─────────────────────────────────────────────────────────────
  const execution = computed(() => scenarioExecution(item.value))
  /** 실시 of the case as the scenario says it: 완료 → 실시, 깨짐 → 불량, 건너뜀 → 안함, 미실행 → 미실시; a running one selects none. */
  const shownExecution = computed<TestCaseExecution | ''>(() => execution.value === 'running' ? '' : execution.value)
  /** 미실시 cannot be recorded: it is what a case shows before its run, and what cancelling a run in flight returns it to. */
  const executionOptions = computed(() => (['not_run', 'done', 'broken', 'skipped'] as const).map(value => ({ value, label: t(k(`execution_${value}`)),
    disabled: value === 'not_run' && execution.value !== 'running' })))
  /** A code case's 실시 is its run's, which only the server ends; a manual case's is recorded here. */
  const resultKey = computed(() => adding.value || !item.value ? 'guard.save_first' : item.value.checkMethod === 'code' ? 'guard.server_result' : null)
  const resultEnabled = computed(() => !resultKey.value && !locked.value && writable.value && !recording.value)
  const resultReason = computed(() => (resultKey.value && !lockNote.value ? t(`gui.inspector.testSpec.${resultKey.value}`) : ''))
  const shownRun = computed(() => (item.value ? scenarioShownRun(item.value, runs.value) : null))
  /** Who recorded the 실시: "Human · Name · Timestamp" (an internal id is shown as the person's name). */
  const resultBy = computed(() => {
    const run = shownRun.value
    if (!run || !['done', 'broken', 'skipped'].includes(execution.value)) return ''
    return [t(k(`by_${run.actorKind === 'human' ? 'human' : 'ai'}`)), personName(run.actorName ?? '') || run.actorName, run.finishedAt ? documentHistoryWhen(run.finishedAt) : null].filter(Boolean).join(' · ')
  })
  const runningWords = computed(() => (execution.value === 'running' ? t('gui.document_window.test.scenario.result_running') : ''))
  const skipping = ref(false), skipReason = ref(''), resultFailure = ref('')
  /** A recorded 안함's reason, whole: the 사유 line under 실시 shows it (not the 실시 line). */
  const skipShown = computed(() => !skipping.value && execution.value === 'skipped' && shownRun.value?.skipReason ? shownRun.value.skipReason : '')
  const resultLine = computed(() => [runningWords.value, resultBy.value].filter(Boolean).join(' · '))
  /** The 실시 whose request is in flight (its button shows it; 안함 on its [기록]), or null; one request at a time. */
  const recordingExecution = ref<TestCaseExecution | null>(null)
  const recording = computed(() => recordingExecution.value !== null)
  watch(() => state.value?.caseId, () => { confirming.value = false; skipping.value = false; skipReason.value = ''; resultFailure.value = ''; saveFailure.value = '' })
  async function record(value: TestCaseExecution, reasonText = '') {
    const found = item.value
    if (!current() || !found || recording.value || !resultEnabled.value) return
    // 미실시: the run in flight is cancelled. 불량 is recorded at once (its reason is its own word); 안함 with its reason.
    const entry: TestScenarioResultEntry | null = value === 'done' ? { state: 'done', outcome: 'pass' }
      : value === 'broken' ? { state: 'broken', reason: t(k('execution_broken')) } : value === 'skipped' ? { state: 'skipped', reason: reasonText } : null
    const execId = found.current?.runState === 'running' ? found.current.execId : null
    if (!entry && !execId) return
    recordingExecution.value = value; resultFailure.value = ''
    try {
      const ok = entry ? await cases.recordExecution(found, entry) : await cases.cancelRun(execId!)
      if (!current()) return
      if (ok) { skipping.value = false; skipReason.value = '' } else resultFailure.value = failureWords() || t(k('result_failed'))
    } finally { if (current()) recordingExecution.value = null }
  }
  function pickExecution(value: string) {
    if (value === 'skipped') { skipping.value = true; return }
    skipping.value = false
    if (value === 'not_run' || value === 'done' || value === 'broken') void record(value)
  }
  function recordSkip() { if (skipReason.value.trim()) void record('skipped', skipReason.value.trim()) }

  // ── 결과 (the review's judgement): not run / pass / fail ──────────────────────────────────────────────────────
  /** The window's two tabs: [작업] (the case and its 실시 · evidence) and [검수] (its 결과 and remarks). */
  const TABS = ['work', 'review'] as const
  const tab = ref<typeof TABS[number]>('work')
  watch(() => state.value?.caseId, () => { tab.value = 'work'; failing.value = false; failNote.value = ''; reviewFailure.value = '' })
  // [삭제] and its confirmation are the [작업] tab's: leaving the tab drops an open confirmation (and a 안함 being written).
  watch(tab, (now) => { if (now !== 'work') { confirming.value = false; skipping.value = false } })
  const shownReview = computed(() => scenarioReviewResult(item.value))
  const failing = ref(false), failNote = ref(''), reviewFailure = ref(''), reviewing = ref<'pass' | 'fail' | null>(null)
  const reviewEnabled = computed(() => !adding.value && !!item.value && !locked.value && writable.value && reviewing.value === null && execution.value !== 'running')
  /** 미실시 is what a case not judged yet shows; it is never pressed. 합격 is for a case carried out (실시 or 안함). */
  const reviewOptions = computed(() => (['not_run', 'pass', 'fail'] as const).map(value => ({ value, label: t(k(`review_${value}`)),
    disabled: value === 'not_run' || (value === 'pass' && execution.value !== 'done' && execution.value !== 'skipped') })))
  /** A review record in words: its one-line reason, who judged and when (the verdict first when asked). */
  const reviewWords = (review: TestScenarioReview, verdict = false) => [verdict ? t(k(`review_${review.verdict}`)) : null, review.note,
    personName(review.reviewerName ?? '') || review.reviewerName || t(k(`by_${review.reviewerKind === 'human' ? 'human' : 'ai'}`)),
    review.createdAt ? documentHistoryWhen(review.createdAt) : null].filter(Boolean).join(' · ')
  /** The current verdict's line: its one-line reason, who judged and when ("reason · reviewer · time"), in the body. */
  const reviewLine = computed(() => {
    const review = item.value?.current?.review
    if (!review || shownReview.value === 'not_run') return ''
    return reviewWords(review)
  })
  // The case's review history (GET /test-cases/{id}/reviews), read for the case shown and again whenever the scenario changes.
  watch(() => [scenarioMode.value && state.value?.open ? item.value?.caseId : null, cases.view.value?.changeSeq] as const, ([id]) => { if (id) void cases.loadReviews(id) }, { immediate: true })
  /** Every earlier review record of the case, newest first (the current verdict is the line above). */
  const reviewHistory = computed(() => {
    const found = item.value, current = found?.current?.review?.reviewId
    const records = found ? [...(cases.reviews.value[found.caseId] ?? [])].reverse() : []
    return records.sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? '')).filter(review => review.reviewId !== current)
      .map(review => ({ id: review.reviewId, words: reviewWords(review, true) }))
  })
  async function review(result: 'pass' | 'fail', note = '') {
    const found = item.value
    if (!current() || !found || !reviewEnabled.value) return
    reviewing.value = result; reviewFailure.value = ''
    try {
      const ok = await cases.review(found, result, note)
      if (!current()) return
      if (ok) { failing.value = false; failNote.value = '' } else reviewFailure.value = failureWords() || t(k('review_failed'))
    } finally { if (current()) reviewing.value = null }
  }
  function pickReview(value: string) {
    if (value === 'fail') { failing.value = true; return }
    failing.value = false
    if (value === 'pass') void review('pass')
  }
  function recordFail() { if (failNote.value.trim()) void review('fail', failNote.value.trim()) }

  // ── [▶ 실행]: the case run of the scenario API (POST /test-cases/{case_id}/runs) ─────────────────────────────────
  const runningCase = computed(() => cases.busy.value === 'run')
  /** A changed check, command or time limit is saved first: ▶ runs the saved case. */
  const runUnsaved = computed(() => !!draft.value && !!item.value && scenarioRunChanged(draft.value))
  const runKey = computed(() => adding.value || !item.value ? 'guard.save_first' : item.value.checkMethod !== 'code' ? 'guard.case_unavailable'
    : execution.value === 'running' ? 'reason.run_active' : null)
  const runEnabled = computed(() => !runKey.value && !locked.value && writable.value && !runUnsaved.value && !checking.value)
  const runTitle = computed(() => {
    if (runUnsaved.value) return t(k(draft.value && item.value && ['check_method', 'run_command'].some(name => name in scenarioCaseChanges(draft.value!)) ? 'run_save_first' : 'run_save_first_timeout'))
    return runKey.value && !readOnlyNote.value ? t(`gui.inspector.testSpec.${runKey.value}`) : ''
  })
  const runReason = computed(() => runTitle.value)
  /** The time limit shown: the case's own, else the card's ⚙ value (scenarioCaseTimeout, as the list's ⏱); the box gives seconds already moved inside 1..30 minutes. */
  const shownTimeout = computed(() => scenarioCaseTimeout(draft.value?.timeoutSec, cardCaseTimeout.value))
  function setTimeoutSec(seconds: number) { if (draft.value && !locked.value && seconds !== shownTimeout.value) draft.value.timeoutSec = seconds }
  const runFailure = ref('')
  async function runCase() {
    const found = item.value
    if (!current() || !found || !runEnabled.value) return
    runFailure.value = ''
    const ok = await cases.runCase(found.caseId)
    if (current() && !ok) runFailure.value = failureWords() || t(k('run_failed'))
  }
  watch(() => state.value?.caseId, () => { runFailure.value = '' })

  // ── Edit buttons: each text in its own modeless window beside this one ─────────────────────────────
  type CaseTextField = 'content' | 'procedure' | 'expected' | 'runCommand'
  /** The command button is there for a code case only, as the command field was. */
  const editFields = computed<CaseTextField[]>(() => ['content', 'procedure', 'expected', ...(draft.value?.checkMethod === 'code' ? ['runCommand' as const] : [])])
  const textLabel = (field: CaseTextField) => t(k(field === 'runCommand' ? 'edit_command' : field))
  const textPlaceholder = (field: CaseTextField) => field === 'content' ? t(k('content_placeholder')) : field === 'runCommand' ? t(k('command_placeholder')) : ''
  const fieldTest = (field: CaseTextField) => field === 'runCommand' ? 'command' : field
  const openTexts = ref<CaseTextField[]>([]), openKinds = ref<TestEvidenceKind[]>([])
  const placed = ref<Record<string, { x: number; y: number; width: number }>>({})
  /**
   * Beside the case window, never over it: the right side, or the left when it has more room, at 420px or narrowed to the
   * room that side has (not under 280px). When neither side has 280px, the case window is moved (and, on a narrow screen,
   * narrowed) so the window fits on its right. Each newly opened one sits a step lower.
   */
  function beside(key: string) {
    const g = shell.value?.geometry() ?? { x: geometry('x', 220), y: geometry('y', 130), width: geometry('width', 640), height: geometry('height', 600) }
    const spot = besideSpot(g, window.innerWidth)
    if (spot.moved) shell.value?.setGeometry({ ...g, x: spot.moved.x, width: spot.moved.width })
    const step = (openTexts.value.length + openKinds.value.length) * 28
    placed.value[key] = { x: spot.x, width: spot.width, y: Math.max(8, Math.min(g.y + 40 + step, window.innerHeight - 240)) }
  }
  function toggleText(field: CaseTextField) {
    if (openTexts.value.includes(field)) { openTexts.value = openTexts.value.filter(name => name !== field); return }
    beside(`text:${field}`); openTexts.value = [...openTexts.value, field]
  }
  function setText(field: CaseTextField, value: string) { if (draft.value && !locked.value) draft.value[field] = value }
  // A manual case has no command: its window closes with the button.
  watch(() => draft.value?.checkMethod, (check) => { if (check !== 'code') openTexts.value = openTexts.value.filter(name => name !== 'runCommand') })
  // Another case in this window: the previous case's text and evidence windows close.
  watch(() => state.value?.caseId, () => { openTexts.value = []; openKinds.value = [] })

  // ── Evidence rows (+ evidence windows) and the remark line ─────────────────────────────────────────
  /** The case's evidence, run by run: the run shown is this attempt, the earlier ones the previous attempts. */
  const evidenceSource = computed(() => (item.value && item.value.caseId in cases.runs.value ? { item: item.value, runs: runs.value } : null))
  const evidence = markRaw(useScenarioEvidence(() => evidenceSource.value, cases))
  function toggleKind(kind: TestEvidenceKind) {
    if (openKinds.value.includes(kind)) { openKinds.value = openKinds.value.filter(name => name !== kind); return }
    beside(`evidence:${kind}`); openKinds.value = [...openKinds.value, kind]
  }
  /** opened from a list row's 📎 — once this case's evidence is read, every kind with files opens in its evidence window. */
  watch(() => [state.value?.evidence, state.value?.caseId, evidenceSource.value?.item.caseId, evidence.ready.value, evidence.failure.value] as const, () => {
    const s = state.value, byKind = evidence.byKind.value
    const kinds = evidenceToOpen({ requested: !!s?.evidence, caseId: s?.caseId ?? null, sourceCaseId: evidenceSource.value?.item.caseId ?? null,
      ready: evidence.ready.value, failed: !!evidence.failure.value, open: openKinds.value,
      counts: { input: byKind.input.length, log: byKind.log.length, output: byKind.output.length } })
    if (!s || !kinds) return
    s.evidence = false
    for (const kind of kinds) toggleKind(kind)
  }, { immediate: true, flush: 'post' })
  const remarkTally = computed(() => {
    const own = item.value ? cases.remarks.value[item.value.caseId] ?? [] : []
    return { open: own.filter(remark => remark.state === 'open').length, resolved: own.filter(remark => remark.state === 'resolved').length }
  })
  const remarkLabel = computed(() => remarkTally.value.open || remarkTally.value.resolved ? t(k('remarks_line'), { open: remarkTally.value.open, resolved: remarkTally.value.resolved }) : t(k('remarks_add')))
  function openRemarks() { const found = item.value; if (found) card.value?.openWindow('remark', found.caseId) }

  // ── [저장] · [삭제] ─────────────────────────────────────────────────────────────────────────────────────────────
  async function save() {
    const d = draft.value, found = item.value
    if (!current() || !d || checking.value || conflict.value || !valid.value || locked.value || unchanged.value) return
    commandCode.value = d.checkMethod === 'code' && !d.runCommand.trim() ? 'command_missing' : null
    if (commandCode.value) return
    checking.value = true; saveFailure.value = ''
    try {
      const id = state.value?.caseId
      // A new case on a card without a scenario makes the scenario first (a refused create is said under the list too).
      const made = adding.value ? await cases.addCase(d) : null
      const ok = adding.value ? !!made : !!found && await cases.saveCase(found, d)
      if (!current()) return
      if (!ok) { saveFailure.value = failureWords(); return }
      if (card.value && id) delete card.value.drafts[`t2:case:${id}`]
      close()
      notifySaved(t(k('saved'), { id: made?.caseLabel ?? found?.caseLabel ?? '' }))
    } finally { if (current()) checking.value = false }
  }
  async function remove() {
    const found = item.value
    if (!confirming.value || tab.value !== 'work' || !current() || !found || conflict.value) return
    saveFailure.value = ''
    removing = true
    const ok = await cases.removeCase(found.caseId).finally(() => { removing = false })
    if (!current()) return
    if (!ok) { saveFailure.value = failureWords(); return }
    if (card.value) delete card.value.drafts[`t2:case:${found.caseId}`]
    close()
    notifySaved(t(k('deleted'), { id: found.caseLabel }))
  }
  /** Adopts the case as it is now: a new draft is made from it (the old one is dropped). */
  function resetDraft() { const id = state.value?.caseId; if (card.value && id) { delete card.value.drafts[`t2:case:${id}`]; confirming.value = false } }
  return { draft, caseLabel, lockNote, cases, TABS, tab, locked, editFields, openTexts, fieldTest, toggleText, textLabel, shownMode, checkOptions, pickMode, runEnabled, runningCase, runTitle, runCase, adding, runReason, commandCode, commandText, runFailure, shownTimeout, setTimeoutSec, skipping, shownExecution, executionOptions, resultEnabled, recordingExecution, pickExecution, resultLine, runningWords, resultBy, skipShown, skipReason, recordSkip, resultReason, resultFailure, evidenceSource, evidence, openKinds, toggleKind, failing, shownReview, reviewOptions, reviewEnabled, reviewing, pickReview, reviewLine, reviewHistory, item, failNote, recordFail, reviewFailure, remarkTally, openRemarks, remarkLabel, conflict, resetDraft, saveReason, saveFailure, confirming, writable, remove, valid, unchanged, checking, saveTitle, unchangedWords, save, placed, setText, textPlaceholder }
}
/** The scenario case's bindings; the evidence and the shared scenario are kept raw (their refs are read as refs). */
const sc = reactive(scenarioCaseWindow())
</script>
<style scoped>
/* The card memo window's form: the fields, then the bar at the bottom. */
.case { display: flex; flex-direction: column; gap: 12px; min-height: 100%; color: var(--fg2-text); font-size: var(--fg2-control-font-size); }
label, .field { display: grid; grid-template-columns: 92px minmax(0, 1fr); gap: 12px; align-items: start; } label > span, .field > span { color: var(--fg2-muted); padding-top: 7px; }
.control { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; } .hint { color: var(--fg2-muted); font-size: 11.5px; }
.skip { display: flex; align-items: center; gap: 6px; width: 100%; }
/* 안함's input on the 사유 line: the height, border and type size of [기록] [취소] and the 실시 buttons beside it, not the window's width. */
.skip > .skip-input { flex: 0 1 240px; width: auto; height: var(--fg2-control-h-sm); padding: 0 10px; border-radius: var(--fg2-control-radius-sm); font-size: 12px; }
/* a recorded 안함's reason: its whole text, wrapped (never cut), level with the 사유 name. */
.skip-text { align-self: stretch; min-width: 0; margin: 0; padding-top: 7px; color: var(--fg2-text); white-space: pre-wrap; overflow-wrap: anywhere; }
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
/* the [작업] [검수] tabs: a line of two, the open one underlined. */
.case-tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--fg2-line); }
.case-tab { padding: 6px 14px; border: 0; border-bottom: 2px solid transparent; background: none; color: var(--fg2-muted); font: inherit; cursor: pointer; }
.case-tab:hover { color: var(--fg2-text); }
.case-tab--on { border-bottom-color: var(--fg2-accent, #3b82f6); color: var(--fg2-text); }
/* The remark line: one button the width of the field. */
.remark-line { width: 100%; padding: 6px 10px; border: 1px solid var(--fg2-line-strong); border-radius: 8px; background: none; color: var(--fg2-yellow, #d9a441); font: inherit; text-align: left; cursor: pointer; }
.remark-line--none { color: var(--fg2-muted); } .remark-line:disabled { cursor: default; opacity: 0.6; }
/* the [검수] tab's earlier review records: one line each, cut with its whole text as the tooltip. */
.review-history { display: flex; flex-direction: column; gap: 2px; align-self: stretch; min-width: 0; margin: 0; padding: 0; list-style: none; }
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
