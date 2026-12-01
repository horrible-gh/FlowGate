<template>
  <!-- settings tab (row, the earlier implementation): the run settings of the selected
       Node. A thin container: the composables read and save, the models decide the values, the choices and
       availability.
       drawn as v7 draws it (insp.js execSettings / testSettings), on every
       조사 · 작업 · 설계 · Custom · 테스트 card, just placed or done alike: the 🔒 실행 중 line of a running
       card, the 지시서 사용 / 생략 row, then the 실행 설정
       block (실행 AI · 재시작 | 검수 AI · 검수 횟수 · 고급 ▾ 실행 제한 시간 · 검수 기준) — or, on a 테스트 card,
       the 시나리오 작성 block (작성 AI | 검수 AI · 검수 횟수; its 실행 block is testRunSettings'). A change is
       saved at once (no save button, no "saved" line). Explanations are tooltips; a refused change is a red !
       beside its control. A Graph card keeps its settings itself (useCardSettings); a v0.1 Flow's Node
       keeps the three of its sequence row (0048, useSettings) and the rest is drawn off. A failed read with
       nothing shown is the read failure icon (why: its tooltip) with a ↻ retry, as on every settings form.
       the progress-after-review row is gone with its setting;
       a RUN card whose instruction is used has the 지시 AI row under it (O2 0007-TR §4-1: none = the run AI,
       then the assigned AI).
       flowgate.v02.0061 T#14: a Graph card is also locked (the same 🔒 실행 중 line, every control off) while its Flow's
       run is running, paused or stopping (`target.editLock`), without waiting for the settings read to say so.
       also while the run's status is not confirmed (`unknown`; the lock line then says so).
       flowgate.v02.0113 T#1 (0002-D 개정 §3.13) replaces the run lock here: only an actually running card is locked
       (the server's `locked` or the node run's `node_running`); a waiting, done or error card takes its settings.
       flowgate.v02.0072 T#3: a Graph work plan (WP) card — the [switch] AI 사전 지시서 작성 line, then the same 실행 설정
       block with its AI named 작업 AI (작업 AI · 재시작 | 검수 AI · 검수 횟수 · 고급 ▾ 실행 제한 시간 · 검수 기준). Each change
       is one card setting saved at once, with the same lock, failure icon and read failure as every card. The switch is
       a card value: nothing writes a pre-instruction from it yet (its tooltip says so) and off deletes no Step's
       pre-instruction; the 작업 / 검수 AI are the card's, not the plan's Steps' AI.
       flowgate.v02.0113 T#4 (0030-M §1, 0029-TR 시안, D 개정 §6.3): the AI tab of a card with AI roles shows four rows —
       지시 AI · 실행 AI · 검수 AI (each its own select with 사용하지 않음; none chosen shows 미설정) and 검수 횟수 (안 함 · 1회 ·
       2회 · 3회) — then [고급 ▾], which opens 실행 설정 (재시작 · 실행 제한 시간 · 검수 기준) and 지시서 검수 (지시서 검수 AI ·
       지시서 검수 횟수). flowgate.v02gui.0029 (0003-CH C안): the fold is gone — each AI row has a ⚙ on its right that opens
       that AI's own advanced settings in a small window under the row (지시 AI: 지시서 검수 AI · 횟수, 실행 AI: 재시작 ·
       실행 제한 시간, 검수 AI: 검수 기준 · 검수 횟수 소진 시); a click outside or Esc closes it, one at a time, closed when a
       card opens; a value picked in it keeps it open. It opens above its row when the Inspector has no room under it
       (else the body scrolls to show it, capped to the body). A ⚙ whose settings differ from their defaults carries a yellow dot. A WP card has no 지시 AI; a card that omits its instruction keeps its 지시 AI and 지시서 검수 off with
       their values kept; 검수 횟수 and 검수 기준 are off while the review AI is 사용하지 않음. No notice, warning, status or
       explanation line is drawn, in the ⚙ window either (0003-CH: what 검수 횟수 소진 시 does is its label's tooltip). Values are saved through the same card settings change as before.
       flowgate.v02test.0081 (0029-T, 시안 v4): the time settings (실행 제한 시간 · 검증 1회 시간) are [number][unit ▾] boxes over
       seconds (`time_limit_sec` / `verify_run_sec`). A test card has one ⚙ — beside the test run zone's 작업 AI, none in the case
       writing zone — whose window (테스트 실행 시간 설정) holds 자동 케이스 · AI 판정 [케이스 수 | 고정] · 1회 시간, and 횟수 only while the
       judgement is 고정; its rows stay in the window, so the AI tab keeps its rows. -->
  <div ref="settingsRoot" class="inspector-settings" data-test="inspector-settings" :data-source="source" :data-kind="kind" :data-status="status">
    <InspectorReadFailure v-if="errorKey" :reason="t(k(errorKey))" @retry="reload" />
    <template v-else>
      <InspectorLockNote v-if="locked" :text="lockText" />
      <InspectorBlock v-if="panel === 'settings' && kind === 'plan'" :locked="locked" class="inspector-settings-line" data-test="settings-pre-instruction">
        <div class="inspector-settings-switch">
          <Toggle
            :model-value="preInstruction.on"
            :disabled="preInstruction.disabled"
            :aria-label="t(k('pre_instruction.label'))"
            data-test="settings-pre-instruction-switch"
            @update:model-value="onPreInstruction"
          />
          <span class="inspector-settings-switch-label" :title="preInstruction.hint" data-test="settings-pre-instruction-label">{{ t(k('pre_instruction.label')) }}</span>
          <InspectorFailureIcon
            v-if="failureOf('pre_instruction_auto')"
            :name="t(k('failed'))"
            :reason="failureOf('pre_instruction_auto')!"
            data-field="pre_instruction_auto"
          />
        </div>
      </InspectorBlock>
      <InspectorBlock v-else-if="panel === 'settings'" :locked="locked" class="inspector-settings-line" data-test="settings-instruction">
        <InspectorControlRow :label="t(k('instruction.label'))" :hint="t(k('instruction.hint'))">
          <template v-if="kind === 'test'">
            <Toggle :model-value="segment('instruction').value === 'use'" :disabled="segment('instruction').disabled" :aria-label="t(k('instruction.label'))" data-test="settings-instruction-switch" @update:model-value="(value: boolean) => onChange('instruction', value ? 'use' : 'omit')" />
            <span>{{ t(k(segment('instruction').value === 'use' ? 'instruction.on' : 'instruction.off')) }}</span>
          </template>
          <InspectorSegment v-else
            :model-value="segment('instruction').value"
            :options="segmentOptions('instruction', ['use', 'omit'])"
            :disabled="segment('instruction').disabled"
            :aria-label="t(k('instruction.label'))"
            data-test="settings-instruction-switch"
            @update:model-value="(value: string) => onChange('instruction', value)"
          />
          <InspectorFailureIcon v-if="failureOf('instruction')" :name="t(k('failed'))" :reason="failureOf('instruction')!" data-field="instruction" />
        </InspectorControlRow>
      </InspectorBlock>
      <InspectorBlock
        v-if="panel === 'ai' && legacyAiShown && instructionAiShown && kind !== 'test'"
        :locked="locked"
        class="inspector-settings-line"
        data-test="settings-instruction-ai"
      >
        <InspectorControlRow :label="t(k('instruction_ai.label'))" :hint="views.instruction_ai.reason ? t(k(views.instruction_ai.reason)) : t(k('instruction_ai.hint'))">
          <Select
            class="inspector-settings-select"
            :model-value="views.instruction_ai.value"
            :options="views.instruction_ai.options.map((option) => ({ value: option.value, label: labelOf(option) }))"
            :disabled="locked || views.instruction_ai.disabled"
            :aria-label="t(k('instruction_ai.label'))"
            data-test="settings-instruction-ai-select"
            @update:model-value="(value: string) => onChange('instruction_ai', value)"
          />
          <InspectorFailureIcon v-if="failureOf('instruction_ai')" :name="t(k('failed'))" :reason="failureOf('instruction_ai')!" data-field="instruction_ai" />
        </InspectorControlRow>
      </InspectorBlock>
      <template v-if="panel === 'ai' && card.node.value?.aiRoles">
        <!-- F81 (0065-T, 시안 aitab.html): a test card's AI tab is an accordion of three zones — 지시서 작성 (지시 AI; its ⚙ the
             brief review), 케이스 작성 and 테스트 실행 (work AI · review AI · review count). One zone is open at a time, the card's
             current stage first; a closed zone's title shows its AI and a yellow dot when a value differs from its default.
             An omitted brief dims its zone (values kept); a written brief shows its 지시 AI as not used. -->
        <template v-if="kind === 'test'">
          <section class="inspector-ai-acc" :class="{ 'is-open': accOpen === 'brief' && !briefOmitted, 'is-off': briefOmitted }" data-test="ai-acc" data-zone="brief">
            <button type="button" class="inspector-ai-acc-head" :disabled="briefOmitted" :aria-expanded="accOpen === 'brief' && !briefOmitted ? 'true' : 'false'" data-test="ai-acc-head" @click="toggleAcc('brief')">
              <span class="inspector-ai-acc-twist">{{ briefOmitted ? '·' : accOpen === 'brief' ? '▾' : '▸' }}</span>
              <span class="inspector-ai-acc-name">{{ t(k('test_zone.brief')) }}</span>
              <span class="inspector-ai-acc-sum" data-test="ai-acc-summary">{{ accSummary('brief') }}</span>
              <span v-if="!briefOmitted && accModified('brief')" class="inspector-ai-acc-dot" :title="t(k('test_zone.changed'))" data-test="ai-acc-dot" />
            </button>
            <div v-if="accOpen === 'brief' && !briefOmitted" class="inspector-ai-acc-body">
              <InspectorBlock :locked="locked" class="inspector-ai-role" :class="{ 'is-gear-open': gearOpen === 'instruction' }" data-zone="brief" data-role="instruction" :data-written="briefWritten ? 'true' : undefined" data-test="settings-instruction-ai">
                <div class="inspector-ai-role-line">
                  <InspectorControlRow :label="t(k('test_zone.instruction_ai'))" :hint="hintOf('instruction_ai')">
                    <Select
                      class="inspector-settings-select"
                      :model-value="briefWritten ? '' : views.instruction_ai.value"
                      :options="instructionAiOptions"
                      :disabled="locked || briefWritten || views.instruction_ai.disabled"
                      :aria-label="t(k('test_zone.instruction_ai'))"
                      data-test="settings-instruction-ai-select"
                      @update:model-value="(value: string) => onChange('instruction_ai', value)"
                    />
                    <InspectorFailureIcon v-if="failureOf('instruction_ai')" :name="t(k('failed'))" :reason="failureOf('instruction_ai')!" data-field="instruction_ai" />
                    <button
                      v-if="gearFields('instruction').length"
                      type="button"
                      class="inspector-ai-gear"
                      :class="{ 'is-open': gearOpen === 'instruction', 'is-modified': gearModified('instruction') }"
                      :aria-label="t(k('test_zone.brief_gear_title'))"
                      :aria-expanded="gearOpen === 'instruction' ? 'true' : 'false'"
                      :title="t(k('test_zone.brief_gear_title'))"
                      :data-modified="gearModified('instruction') ? 'true' : undefined"
                      data-gear="instruction"
                      data-test="inspector-ai-gear"
                      @click="toggleGear('instruction')"
                    ><LineIcon name="settings" /></button>
                  </InspectorControlRow>
                  <Teleport to="body">
                    <div
                      v-if="gearOpen === 'instruction'"
                      :ref="(element) => setGearPop('instruction', element)"
                      class="inspector-ai-pop"
                      :class="{ 'is-above': gearPlace === 'above' }"
                      :style="gearStyle"
                      :data-place="gearPlace"
                      role="dialog"
                      :aria-label="t(k('test_zone.brief_gear_title'))"
                      data-for="instruction"
                      data-test="inspector-ai-advanced"
                    >
                      <div class="inspector-ai-pop-title">{{ t(k('test_zone.brief_gear_title')) }}</div>
                      <InspectorControlRow v-for="field in gearFields('instruction')" :key="field" :label="advancedLabel(field)" :hint="hintOf(field)">
                        <Select
                          :class="{ 'is-modified': fieldModified(field) }"
                          :model-value="views[field].value"
                          :options="optionsOf(field)"
                          :disabled="locked || briefWritten || views[field].disabled"
                          :aria-label="advancedLabel(field)"
                          :data-field="field"
                          :data-modified="fieldModified(field) ? 'true' : undefined"
                          @update:model-value="(value: string) => onAiChange(field, value)"
                        />
                        <InspectorFailureIcon v-if="failureOf(field)" :name="t(k('failed'))" :reason="failureOf(field)!" />
                      </InspectorControlRow>
                    </div>
                  </Teleport>
                </div>
              </InspectorBlock>
            </div>
          </section>
          <section class="inspector-ai-acc" :class="{ 'is-open': accOpen === 'case_write' }" data-test="ai-acc" data-zone="case_write">
            <button type="button" class="inspector-ai-acc-head" :aria-expanded="accOpen === 'case_write' ? 'true' : 'false'" data-test="ai-acc-head" @click="toggleAcc('case_write')">
              <span class="inspector-ai-acc-twist">{{ accOpen === 'case_write' ? '▾' : '▸' }}</span>
              <span class="inspector-ai-acc-name">{{ t(k('test_zone.case_write')) }}</span>
              <span class="inspector-ai-acc-sum" data-test="ai-acc-summary">{{ accSummary('case_write') }}</span>
              <span v-if="accModified('case_write')" class="inspector-ai-acc-dot" :title="t(k('test_zone.changed'))" data-test="ai-acc-dot" />
            </button>
            <div v-if="accOpen === 'case_write'" class="inspector-ai-acc-body">
          <InspectorBlock v-for="item in shownRoleRows" :key="`case_write:${item.role}`" :locked="locked" class="inspector-ai-role" data-zone="case_write" :data-role="item.role" :data-key="TEST_AI_ZONES.case_write[item.role as 'execution' | 'review']">
            <div class="inspector-ai-role-line">
              <InspectorControlRow :label="roleLabel(item.role)">
                <AiRoleSelect plain :model-value="item.selected" :providers="card.node.value.aiRoles.options" :label="roleLabel(item.role)" :display-name="item.displayName" :state="item.state" :cause="item.cause" :disabled="roleDisabled(item.field)" @update:model-value="value => changeRole(item.field, value)" />
                <InspectorFailureIcon v-if="failureOf(item.field)" :name="t(k('failed'))" :reason="failureOf(item.field)!" />
              </InspectorControlRow>
            </div>
          </InspectorBlock>
          <InspectorBlock v-if="card.node.value.fields.case_review_count" :locked="locked" data-test="ai-zone-review-count" data-zone="case_write" :data-key="TEST_AI_ZONES.case_write.review_count">
            <InspectorControlRow :label="t(runKey('review_count'))" :hint="hintOf('case_review_count')">
              <Select :model-value="views.case_review_count.value" :options="optionsOf('case_review_count')" :disabled="locked || views.case_review_count.disabled" :aria-label="t(runKey('review_count'))" @update:model-value="(value: string) => onAiChange('case_review_count', value)" />
            </InspectorControlRow>
          </InspectorBlock>
            </div>
          </section>
        </template>
        <div :class="kind === 'test' ? ['inspector-ai-acc', { 'is-open': accOpen === 'test_run' }] : 'inspector-ai-plain'" :data-test="kind === 'test' ? 'ai-acc' : undefined" :data-zone="kind === 'test' ? 'test_run' : undefined">
        <button v-if="kind === 'test'" type="button" class="inspector-ai-acc-head" :aria-expanded="accOpen === 'test_run' ? 'true' : 'false'" data-test="ai-acc-head" @click="toggleAcc('test_run')">
          <span class="inspector-ai-acc-twist">{{ accOpen === 'test_run' ? '▾' : '▸' }}</span>
          <span class="inspector-ai-acc-name">{{ t(k('test_zone.test_run')) }}</span>
          <span class="inspector-ai-acc-sum" data-test="ai-acc-summary">{{ accSummary('test_run') }}</span>
          <span v-if="accModified('test_run')" class="inspector-ai-acc-dot" :title="t(k('test_zone.changed'))" data-test="ai-acc-dot" />
        </button>
        <div v-if="kind !== 'test' || accOpen === 'test_run'" :class="kind === 'test' ? 'inspector-ai-acc-body' : 'inspector-ai-plain'">
        <InspectorBlock v-for="item in shownRoleRows" :key="item.role" :locked="locked" class="inspector-ai-role" :class="{ 'is-gear-open': gearOpen === item.role }" :data-role="item.role" :data-held="item.held ? 'true' : undefined" :data-written="item.written ? 'true' : undefined">
          <div class="inspector-ai-role-line">
            <InspectorControlRow :label="roleLabel(item.role)">
              <AiRoleSelect plain :model-value="item.selected" :providers="card.node.value.aiRoles.options" :label="roleLabel(item.role)" :display-name="item.displayName" :state="item.state" :cause="item.cause" :disabled="item.held || roleDisabled(item.field)" @update:model-value="value => changeRole(item.field, value)" />
              <InspectorFailureIcon v-if="failureOf(item.field)" :name="t(k('failed'))" :reason="failureOf(item.field)!" />
              <button
                v-if="gearFields(item.role).length"
                type="button"
                class="inspector-ai-gear"
                :class="{ 'is-open': gearOpen === item.role, 'is-modified': gearModified(item.role) }"
                :aria-label="t('gui.inspector.ai.advanced_open', { role: roleLabel(item.role) })"
                :aria-expanded="gearOpen === item.role ? 'true' : 'false'"
                :title="gearTitle(item.role)"
                :data-modified="gearModified(item.role) ? 'true' : undefined"
                :data-gear="item.role"
                data-test="inspector-ai-gear"
                @click="toggleGear(item.role)"
              ><LineIcon name="settings" /></button>
            </InspectorControlRow>
            <!-- 0031-T: the window is drawn on the page's top layer (body), placed by its ⚙ (see placeGear), so the
                 Inspector's scroll area and its blocks (each a layout container) can no longer cut it. -->
            <Teleport to="body">
            <div
              v-if="gearOpen === item.role"
              :ref="(element) => setGearPop(item.role, element)"
              class="inspector-ai-pop"
              :class="{ 'is-above': gearPlace === 'above' }"
              :style="gearStyle"
              :data-place="gearPlace"
              role="dialog"
              :aria-label="gearWindowTitle(item.role)"
              :data-for="item.role"
              data-test="inspector-ai-advanced"
            >
              <div class="inspector-ai-pop-title">{{ gearWindowTitle(item.role) }}</div>
              <InspectorControlRow v-for="field in gearFields(item.role)" :key="field" :label="advancedLabel(field)" :hint="hintOf(field)">
                <!-- flowgate.v02test.0081: a time setting is [number][unit ▾] (seconds); the AI judgement is [케이스 수 | 고정]. -->
                <InspectorDurationInput
                  v-if="cardSettingsIsDurationField(field)"
                  :class="{ 'is-modified': fieldModified(field) }"
                  :model-value="durationOf(field)"
                  :min="DURATION_RANGE[field][0]"
                  :max="DURATION_RANGE[field][1]"
                  :disabled="locked || views[field].disabled"
                  :label="advancedLabel(field)"
                  :data-field="field"
                  :data-modified="fieldModified(field) ? 'true' : undefined"
                  :test-id="`inspector-run-settings-${field}`"
                  @update:model-value="(seconds: number) => onAiChange(field, String(seconds))"
                />
                <InspectorSegment
                  v-else-if="field === 'ai_judge_mode'"
                  :class="{ 'is-modified': fieldModified(field) }"
                  :model-value="views[field].value || AI_JUDGE_MODE_DEFAULT"
                  :options="views[field].options.map((option) => ({ value: option.value, label: labelOf(option), title: null }))"
                  :disabled="locked || views[field].disabled"
                  :aria-label="advancedLabel(field)"
                  :data-field="field"
                  :data-modified="fieldModified(field) ? 'true' : undefined"
                  :data-test="`inspector-run-settings-${field}`"
                  @update:model-value="(value: string) => onAiChange(field, value)"
                />
                <Select
                  v-else
                  :class="{ 'is-modified': fieldModified(field) }"
                  :model-value="selectValue(field)"
                  :options="optionsOf(field)"
                  :disabled="locked || (isInstructionReview(field) && instructionHeld) || views[field].disabled"
                  :aria-label="advancedLabel(field)"
                  :data-test="isInstructionReview(field) ? undefined : `inspector-run-settings-${field}`"
                  :data-field="field"
                  :data-modified="fieldModified(field) ? 'true' : undefined"
                  @update:model-value="(value: string) => onAiChange(field, value)"
                />
                <input
                  v-if="verifyCustomShown(field)"
                  class="inspector-ai-custom"
                  type="number"
                  inputmode="numeric"
                  step="1"
                  :min="verifyCustomRange(field)[0]"
                  :max="verifyCustomRange(field)[1] ?? undefined"
                  :value="verifyCustomText(field)"
                  :disabled="locked || views[field].disabled"
                  :aria-label="advancedLabel(field)"
                  :aria-invalid="verifyCustomInvalid(field) ? 'true' : undefined"
                  :data-field="field"
                  :data-test="`inspector-run-settings-${field}-custom`"
                  @input="(event: Event) => onVerifyCustomInput(field, (event.target as HTMLInputElement).value)"
                  @keydown.enter.prevent="commitVerifyCustom(field)"
                  @change="commitVerifyCustom(field)"
                />
                <InspectorFailureIcon v-if="failureOf(field)" :name="t(k('failed'))" :reason="failureOf(field)!" />
              </InspectorControlRow>
            </div>
            </Teleport>
          </div>
        </InspectorBlock>
        <InspectorBlock v-if="card.node.value.fields.review_count" :locked="locked" data-test="ai-review-count">
          <InspectorControlRow :label="t(runKey('review_count'))" :hint="hintOf('review_count')">
            <Select
              :model-value="views.review_count.value"
              :options="optionsOf('review_count')"
              :disabled="locked || views.review_count.disabled"
              :aria-label="t(runKey('review_count'))"
              data-test="inspector-run-settings-review_count"
              @update:model-value="(value: string) => onAiChange('review_count', value)"
            />
            <InspectorFailureIcon v-if="failureOf('review_count')" :name="t(k('failed'))" :reason="failureOf('review_count')!" data-field="review_count" />
          </InspectorControlRow>
        </InspectorBlock>
        </div>
        </div>
      </template>
      <!-- F81: the older form of a test card draws the same two zones (the case writing block, then the test run block). -->
      <InspectorRunSettings v-if="panel === 'ai' && legacyAiShown && kind === 'test'"
        layout="scenario"
        :title="t(k('test_zone.case_write'))"
        data-zone="case_write"
        :fields="runFields"
        :labels="runLabels"
        :locked="locked"
        @update:field="onChange"
      />
      <InspectorRunSettings v-if="(panel === 'ai' && legacyAiShown) || source === 'sequence'"
        :layout="kind === 'test' ? 'scenario' : 'run'"
        :title="kind === 'test' ? t(k('test_zone.test_run')) : undefined"
        :data-zone="kind === 'test' ? 'test_run' : undefined"
        :fields="runFields"
        :hide-missing="!!card.node.value?.aiRoles"
        :labels="runLabels"
        :locked="locked"
        :advanced-open="advancedOpen"
        @update:advanced-open="advancedOpen = $event"
        @update:field="onChange"
      />
      <InspectorBlock v-if="panel === 'ai' && legacyAiShown && kind === 'run' && card.node.value?.fields.instruction?.value !== 'omit'" data-test="instruction-review">
        <InspectorControlRow v-for="field in instructionReviewFields" :key="field" :label="t(`gui.inspector.ai.${field}`)">
          <Select :model-value="views[field].value" :options="views[field].options.map(option => ({ value: option.value, label: labelOf(option) }))" :disabled="views[field].disabled" :data-field="field" @update:model-value="value => onChange(field, value)" />
          <InspectorFailureIcon v-if="failureOf(field)" :name="t(k('failed'))" :reason="failureOf(field)!" />
        </InspectorControlRow>
      </InspectorBlock>
      <InspectorBlock v-if="panel === 'settings' && kind === 'test'" :title="t(k('result_check'))" data-test="settings-result-check">
        <InspectorControlRow v-for="field in resultFields" :key="field" :label="t(k(`${field}.label`))" :hint="views[field].reason ? t(k(views[field].reason!)) : undefined">
          <Select :model-value="views[field].value" :options="views[field].options.map((option) => ({ value: option.value, label: labelOf(option) }))" :disabled="views[field].disabled" :aria-label="t(k(`${field}.label`))" :data-test="`settings-${field}`" @update:model-value="(value: string) => onChange(field, value)" />
          <InspectorFailureIcon v-if="failureOf(field)" :name="t(k('failed'))" :reason="failureOf(field)!" :data-field="field" />
        </InspectorControlRow>
      </InspectorBlock>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useTestCard } from '../testSpec/useTestCard'
import Select from '../../../../../components/ui/Select.vue'
import Toggle from '../../../../../components/ui/Toggle.vue'
import LineIcon from '../../../../../components/ui/LineIcon.vue'
import InspectorBlock from '../../parts/InspectorBlock.vue'
import InspectorControlRow from '../../parts/InspectorControlRow.vue'
import InspectorFailureIcon from '../../parts/InspectorFailureIcon.vue'
import InspectorLockNote from '../../parts/InspectorLockNote.vue'
import InspectorReadFailure from '../../parts/InspectorReadFailure.vue'
import InspectorRunSettings, { type InspectorRunSettingsField, type InspectorRunSettingsFields } from '../../parts/InspectorRunSettings.vue'
import InspectorSegment, { type InspectorSegmentOption } from '../../parts/InspectorSegment.vue'
import InspectorDurationInput from '../../parts/InspectorDurationInput.vue'
import { inspectorSettingsKind, type InspectorTarget } from '../../inspectorTarget'
import {
  CARD_SETTINGS_FIELDS,
  cardSettingsAiOptions,
  cardSettingsChoiceOptions,
  cardSettingsDisabledReason,
  cardSettingsErrorKey,
  cardSettingsFailureKey,
  cardSettingsFailureText,
  cardSettingsInstructionAiShown,
  cardSettingsDurationSeconds,
  cardSettingsIsAiField,
  cardSettingsIsDurationField,
  cardSettingsIsVerifyField,
  cardSettingsJudgeRunsShown,
  cardSettingsReviewOff,
  cardSettingsSwitchOn,
  cardSettingsText,
  cardSettingsValue,
  cardSettingsValueOf,
  cardSettingsVerifyCustomValue,
  AI_JUDGE_MODE_DEFAULT,
  AI_JUDGE_RUNS_DEFAULT,
  DURATION_DEFAULT,
  DURATION_RANGE,
  VERIFY_CUSTOM,
  VERIFY_RANGE,
  type CardSettingsField,
} from './cardSettingsModel'
import { settingsRowPhase, type SettingsField, type SettingsOption } from './settingsModel'
import { useSharedCardSettings } from './useCardSettings'
import { AiRoleSelect, installAiRoleMessages } from '@/features/ai'
import type { AiRoleValue } from '@/features/document'
import { visibleReviewCountOptions } from './reviewCountModel'
import { AI_ADVANCED_FIELDS, AI_FIELDS, AI_GEAR_FIELDS, TEST_AI_ZONES, TEST_GEAR_FIELDS, cardRoleRows, instructionWritten } from './cardRolesModel'
import { useSettings } from './useSettings'
import { useSettingsGearWindow } from './useSettingsGearWindow'

const props = withDefaults(defineProps<{ target: InspectorTarget; panel?: 'settings' | 'ai' }>(), { panel: 'settings' })

const composer = useI18n({ useScope: 'global' })
installAiRoleMessages(composer)
const { t } = composer

const k = (key: string) => `gui.inspector.settings.${key}`

/** card = a Graph card (card settings); sequence = a v0.1 Flow's Node (its sequence row). */
const source = computed<'card' | 'sequence'>(() => (props.target.nodeType !== null ? 'card' : 'sequence'))
const kind = computed<'run' | 'test' | 'plan'>(() => {
  const settingsKind = inspectorSettingsKind(props.target)
  return settingsKind === 'test' || settingsKind === 'plan' ? settingsKind : 'run'
})

const testCard = useTestCard(() => kind.value === 'test' ? props.target : null)
const ownCard = useSharedCardSettings(() => (source.value === 'card' && kind.value !== 'test' ? props.target : null))
const card = {
  node: computed(() => kind.value === 'test' ? testCard.value?.settings.node.value ?? null : ownCard.node.value),
  choices: computed(() => kind.value === 'test' ? testCard.value?.settings.choices.value ?? null : ownCard.choices.value),
  pending: computed(() => kind.value === 'test' ? testCard.value?.settings.pending.value ?? {} : ownCard.pending.value),
  status: computed(() => kind.value === 'test' ? testCard.value?.settings.status.value ?? 'idle' : ownCard.status.value),
  errorKind: computed(() => kind.value === 'test' ? testCard.value?.settings.errorKind.value ?? null : ownCard.errorKind.value),
  failure: computed(() => kind.value === 'test' ? testCard.value?.settings.failure.value ?? null : ownCard.failure.value),
  blocked: computed(() => kind.value === 'test' ? testCard.value?.settings.blocked.value ?? null : ownCard.blocked.value),
  placing: computed(() => kind.value === 'test' ? testCard.value?.settings.placing.value ?? false : ownCard.placing.value),
  change: (field: CardSettingsField, value: unknown) => kind.value === 'test' ? testCard.value?.changeSetting(field, value) : ownCard.change(field, value),
  reload: () => kind.value === 'test' ? testCard.value?.reload() : ownCard.reload(),
}
const resultFields = ['result_cause', 'follow_scope'] as const
const instructionReviewFields = computed(() => AI_ADVANCED_FIELDS.instructionReview.filter(field => aiFieldOf(field)))
/** flowgate.v02gui.0032: a written instruction shows its 지시 AI as 사용하지 않음 (held). */
const instructionHasBody = computed(() => instructionWritten(props.target.cardDocuments))
const roleRows = computed(() => cardRoleRows(card.node.value?.aiRoles, cardSettingsValue(card.node.value, card.pending.value, 'instruction'), card.pending.value, instructionHasBody.value))
/** F81: a test card has no instruction AI row; its rows are drawn once per zone. */
const shownRoleRows = computed(() => kind.value === 'test' ? roleRows.value.filter(item => item.role !== 'instruction') : roleRows.value)
function roleLabel(role: string): string {
  if (role === 'execution' && kind.value === 'plan') return t(k('plan.run_ai'))
  if (role === 'execution' && kind.value === 'test') return t(k('test_zone.work_ai'))
  return t(`gui.aiRoles.${role}`)
}
function roleDisabled(field: string): boolean {
  return cardReason.value !== null || !!card.pending.value[field] || !card.node.value?.aiRoles || card.node.value.aiRoles.optionsState !== 'ok' || card.node.value.settingsVersion === undefined
}
function changeRole(field: 'instruction_role' | 'execution_role' | 'review_role', value: AiRoleValue) {
  if (field === 'instruction_role' && (instructionHeld.value || instructionHasBody.value)) return
  if (!roleDisabled(field)) void card.change(field, value)
}
/** flowgate.v02.0113 T#4: an omitted instruction keeps its 지시 AI and instruction review values, off. */
const instructionHeld = computed(() => cardSettingsValue(card.node.value, card.pending.value, 'instruction') === 'omit')
/** F81: the test card's brief — omitted (the 지시서 작성 zone is off, its values kept) and written (지시 AI not called). */
const briefOmitted = computed(() => card.node.value?.brief?.omitted ?? instructionHeld.value)
const briefWritten = computed(() => card.node.value?.brief?.written
  ?? !!props.target.cardDocuments?.some(line => line.slot === 'brief' && line.docId !== null && line.hasBody === true))
type TestAccZone = 'brief' | 'case_write' | 'test_run'
const accOpen = ref<TestAccZone | null>(null)
/** The zone of the card's current stage: brief before its brief is written, case writing until a scenario exists, then the test run. */
function stageZone(): TestAccZone {
  const stage = testCard.value?.presentation.value.stage ?? 1
  if (stage === 1 && !briefOmitted.value && !briefWritten.value && card.node.value?.fields.instruction_ai) return 'brief'
  return stage <= 2 ? 'case_write' : 'test_run'
}
watch([() => props.target.nodeId, () => kind.value === 'test' && card.node.value !== null], ([, ready], previous) => {
  if (!ready) return
  if (accOpen.value === null || previous?.[0] !== props.target.nodeId) accOpen.value = stageZone()
}, { immediate: true })
function toggleAcc(zone: TestAccZone) {
  if (zone === 'brief' && briefOmitted.value) return
  gearOpen.value = null
  accOpen.value = zone
}
const instructionAiOptions = computed(() => views.value.instruction_ai.options.map(option => ({
  value: option.value, label: option.value === '' ? t('gui.aiRoles.not_used') : labelOf(option) })))
function optionLabel(field: CardSettingsField): string {
  return optionsOf(field).find(option => option.value === views.value[field].value)?.label ?? ''
}
function roleName(role: 'execution' | 'review'): string {
  const item = shownRoleRows.value.find(row => row.role === role)
  if (!item) return t('gui.aiRoles.unset')
  if (item.selected?.kind === 'not_used') return t('gui.aiRoles.not_used')
  const id = item.selected?.kind === 'assigned' ? item.selected.providerId : item.providerId
  return card.node.value?.aiRoles?.options.find(option => option.id === id)?.name ?? item.displayName ?? t('gui.aiRoles.unset')
}
/** A closed zone's title line: its AI (and review count) as picked now. */
function accSummary(zone: TestAccZone): string {
  if (zone === 'brief') {
    if (briefOmitted.value) return t(k('test_zone.brief_omitted'))
    if (briefWritten.value) return t(k('test_zone.brief_written'))
    return t(k('test_zone.sum_instruction'), { name: views.value.instruction_ai.value ? optionLabel('instruction_ai') : t('gui.aiRoles.not_used') })
  }
  const count = zone === 'case_write' ? 'case_review_count' : 'review_count'
  return [t(k('test_zone.sum_work'), { name: roleName('execution') }), t(k('test_zone.sum_review'), { name: roleName('review') }),
    card.node.value?.fields[count] ? optionLabel(count) : ''].filter(Boolean).join(' · ')
}
function accModified(zone: TestAccZone): boolean {
  if (zone === 'brief') return fieldModified('instruction_ai') || gearModified('instruction')
  if (zone === 'case_write') return fieldModified('case_review_count')
  return fieldModified('review_count') || gearModified('execution')
}
/** a field the card's kind puts on the AI tab and the card has. */
function aiFieldOf(field: CardSettingsField): boolean {
  return (AI_FIELDS[kind.value] as readonly string[]).includes(field) && !!card.node.value?.fields[field]
}
type GearRole = keyof typeof AI_GEAR_FIELDS
/**
 * flowgate.v02gui.0029 (0003-CH Coff): the advanced items each AI row's ⚙ opens, for the fields the card has (a 테스트
 * card has none, so no ⚙). An item whose AI row the server does not give stays reachable under the 실행 AI's ⚙ (else
 * the last row's), so no setting drops off the tab.
 */
const gearGroups = computed(() => {
  // flowgate.v02test.0081: a test card's one ⚙ is its test run work AI's — the time settings, 횟수 only while fixed.
  if (kind.value === 'test') {
    const judgeFixed = cardSettingsJudgeRunsShown(cardSettingsValue(card.node.value, card.pending.value, 'ai_judge_mode'))
    const fields = (TEST_GEAR_FIELDS as readonly CardSettingsField[]).filter(field => aiFieldOf(field) && (field !== 'ai_judge_runs' || judgeFixed))
    const out: Partial<Record<GearRole, CardSettingsField[]>> = fields.length && roleRows.value.some(row => row.role === 'execution') ? { execution: fields } : {}
    // F81: the 지시서 작성 zone's ⚙ — the brief review AI and its count.
    const brief = (AI_ADVANCED_FIELDS.instructionReview as readonly CardSettingsField[]).filter(field => !!card.node.value?.fields[field])
    if (brief.length) out.instruction = brief
    return out
  }
  const rows = roleRows.value.map(row => row.role)
  const own = (role: GearRole) => (AI_GEAR_FIELDS[role] as readonly CardSettingsField[]).filter(field => aiFieldOf(field))
  const out: Partial<Record<GearRole, CardSettingsField[]>> = {}
  for (const role of rows) out[role] = own(role)
  const orphans = (Object.keys(AI_GEAR_FIELDS) as GearRole[]).filter(role => !rows.includes(role)).flatMap(own)
  const host = rows.includes('execution') ? 'execution' : rows[rows.length - 1]
  if (orphans.length && host) out[host] = [...(out[host] ?? []), ...orphans]
  return out
})
function gearFields(role: string): readonly CardSettingsField[] {
  return gearGroups.value[role as GearRole] ?? []
}
const isInstructionReview = (field: CardSettingsField) => (AI_ADVANCED_FIELDS.instructionReview as readonly string[]).includes(field)
function advancedLabel(field: CardSettingsField): string {
  return isInstructionReview(field) ? t(`gui.inspector.ai.${field}`) : fieldLabel(field)
}
/** A field whose shown value (a sent one included) is not the server's default for it (the contract's when it sends none). */
function fieldModified(field: CardSettingsField): boolean {
  const item = card.node.value?.fields[field]
  if (!item) return false
  const fallback = cardSettingsIsDurationField(field)
    ? DURATION_DEFAULT[field]
    : field === 'ai_judge_mode'
      ? AI_JUDGE_MODE_DEFAULT
      : field === 'ai_judge_runs'
        ? AI_JUDGE_RUNS_DEFAULT
        : null
  const value = cardSettingsValue(card.node.value, card.pending.value, field)
  return cardSettingsText(value ?? fallback) !== cardSettingsText(item.default ?? fallback)
}
/** The ⚙ window's title: the AI's advanced settings, or the test card's 테스트 실행 시간 설정. */
function gearWindowTitle(role: string): string {
  return kind.value === 'test' ? t(k('test_zone.time_title')) : t('gui.inspector.ai.advanced_title', { role: roleLabel(role) })
}
/** A time setting's shown seconds (the one sent and not answered yet, else the read's), or null. */
function durationOf(field: CardSettingsField): number | null {
  return cardSettingsDurationSeconds(cardSettingsValue(card.node.value, card.pending.value, field))
}
const gearModified = (role: string) => gearFields(role).some(fieldModified)
function gearTitle(role: string): string {
  const name = t('gui.inspector.ai.advanced_open', { role: roleLabel(role) })
  return gearModified(role) ? `${name} · ${t('gui.inspector.ai.advanced_changed')}` : name
}
const { gearOpen, toggleGear, settingsRoot, gearPlace, gearStyle, setGearPop } = useSettingsGearWindow()
watch([() => props.target.nodeId, () => props.panel], () => { gearOpen.value = null; verifyCustom.value = {} })
const runKey = (key: string) => `gui.designer.inspector.run_settings.${key}`
const sequence = useSettings(() => (source.value === 'sequence' ? props.target : null))

/** The 0048 sequence fields behind the v7 items; the other items have no place on a sequence row. */
const SEQUENCE_FIELD: Readonly<Partial<Record<CardSettingsField, SettingsField>>> = {
  run_ai: 'provider',
  review_count: 'reviewCount',
  review_ai: 'reviewer',
}

const advancedOpen = ref(false)

const status = computed(() => (source.value === 'card' ? card.status.value : sequence.status.value))

const errorKey = computed(() => {
  if (source.value === 'card') {
    const failed = card.errorKind.value
    return failed && !card.node.value ? cardSettingsErrorKey(failed) : null
  }
  return sequence.errorKey.value && !sequence.row.value ? sequence.errorKey.value : null
})

/**
 * a Graph card is locked only while it actually runs — the server's card lock
 * (`locked`) or its node run's `node_running` (an AI execution of it requested / running, or its AI review), the same
 * judgement — never because its Flow's run is running or the node is merely open (a person's or a setup wait). Until
 * the run status is confirmed (`editLock` `unknown`) it still waits.
 */
function cardLocked(): boolean {
  // the unconfirmed run status only waits until the card's own settings are read — after that the
  // server's answer (`locked`, which already holds `node_running`) decides.
  return card.node.value?.locked === true || props.target.nodeRun?.nodeRunning === true || (props.target.editLock === 'unknown' && card.node.value === null)
}

/** The 🔒 실행 중 line: an actually running card (see `cardLocked`), or a v0.1 step started and not done yet. */
const locked = computed(() => {
  if (source.value === 'card') return cardLocked()
  const row = sequence.row.value
  return row !== null && settingsRowPhase(row) === 'in_progress'
})

/** TR0031 rev1: the lock line while only the unconfirmed run status locks the card (else the 🔒 실행 중 line). */
const lockText = computed(() =>
  source.value === 'card' && card.node.value === null && props.target.nodeRun?.nodeRunning !== true && props.target.editLock === 'unknown'
    ? t('gui.designer.center.run_lock_pending')
    : null,
)

/** Why nothing on a Graph card can change now (message key), or null. */
const cardReason = computed(() => {
  if (kind.value === 'test' && testCard.value) {
    const reason = testCard.value.can('settingChange').reason
    if (reason === 'guard.writing') return 'reason.writing'
    if (reason === 'reason.forbidden') return 'reason.forbidden'
  }
  return cardSettingsDisabledReason({
    readOnly: props.target.readOnly,
    settingsReadOnly: props.target.settingsReadOnly,
    placing: card.placing.value,
    read: card.node.value !== null,
    locked: cardLocked(),
    blocked: card.blocked.value,
  })
})

const labelOf = (option: SettingsOption) => option.label ?? t(k(option.key ?? ''), option.params)

interface FieldView {
  readonly value: string
  readonly options: readonly SettingsOption[]
  readonly disabled: boolean
  /** Why it is off (message key), or null. */
  readonly reason: string | null
}

function cardField(field: CardSettingsField): FieldView {
  const node = card.node.value
  const value = cardSettingsValue(node, card.pending.value, field)
  let options: SettingsOption[]
  if (field === 'instruction_review_ai') {
    options = [{ value: '', label: t('gui.aiRoles.card_review'), key: null, params: {} }, ...cardSettingsAiOptions('review_ai', node?.aiRoles?.options ?? card.choices.value?.providers ?? [], value).slice(1)]
  } else if (cardSettingsIsAiField(field)) options = cardSettingsAiOptions(field, card.choices.value?.providers ?? [], value)
  else options = cardSettingsChoiceOptions(field, node?.fields[field]?.choices, value)
  let reason = cardReason.value
  if (!reason && field in card.pending.value) reason = 'reason.busy'
  if (reason === null && field === 'review_ai' && cardSettingsReviewOff(cardSettingsValue(node, card.pending.value, 'review_count'))) reason = 'reason.review_off'
  const reviewSelected = 'review_role' in card.pending.value ? card.pending.value.review_role as AiRoleValue : node?.aiRoles?.roles.review?.selected
  if (!reason && (field === 'review_count' || field === 'review_basis') && reviewSelected?.kind === 'not_used') reason = 'reason.review_off'
  if (!reason && field === 'after_review_exhausted') {
    const resultOff = reviewSelected?.kind === 'not_used' || cardSettingsReviewOff(cardSettingsValue(node, card.pending.value, 'review_count'))
    const instructionOff = kind.value !== 'run' || instructionHeld.value || cardSettingsReviewOff(cardSettingsValue(node, card.pending.value, 'instruction_review_count'))
    if (resultOff && instructionOff) reason = 'reason.review_off'
  }
  return { value: cardSettingsText(value), options, disabled: reason !== null, reason }
}

function sequenceField(field: CardSettingsField): FieldView {
  const mapped = SEQUENCE_FIELD[field]
  if (!mapped) return { value: '', options: [], disabled: true, reason: 'reason.no_place' }
  const view = sequence.fields.value?.[mapped]
  const item = sequence.availability.value[mapped]
  const row = sequence.row.value
  let reason = item.reason
  if (row && settingsRowPhase(row) === 'done') reason = 'reason.done'
  return { value: view?.value ?? '', options: view?.options ?? [], disabled: !item.enabled || reason === 'reason.done', reason }
}

const views = computed(() => {
  const out = {} as Record<CardSettingsField, FieldView>
  const fields = new Set<CardSettingsField>([...CARD_SETTINGS_FIELDS.run, ...CARD_SETTINGS_FIELDS.test, ...CARD_SETTINGS_FIELDS.plan, 'instruction_review_ai', 'instruction_review_count'])
  for (const field of fields) out[field] = source.value === 'card' ? cardField(field) : sequenceField(field)
  return out
})

/** the WP card's AI pre-instruction writing switch: its value, whether it may change, its tooltip. */
const preInstruction = computed(() => {
  const view = views.value.pre_instruction_auto
  const on = cardSettingsSwitchOn(cardSettingsValue(card.node.value, card.pending.value, 'pre_instruction_auto'))
  const hint = t(k('pre_instruction.hint'))
  return { on, disabled: !view || view.disabled, hint: view?.reason ? `${t(k(view.reason))} · ${hint}` : hint }
})

/** The switch sends its one value (true / false) at once; nothing else changes with it (no plan document write). */
function onPreInstruction(on: boolean) {
  if (preInstruction.value.disabled) return
  void card.change('pre_instruction_auto', on)
}

function segment(field: 'instruction') {
  const view = views.value[field]
  return { value: view.value === '' ? null : view.value, disabled: view.disabled }
}

function segmentOptions(field: 'instruction', values: readonly string[]): InspectorSegmentOption[] {
  const reason = views.value[field].reason
  return values.map((value) => ({ value, label: t(k(`${field}.${value}`)), title: reason ? t(k(reason)) : null }))
}

/** flowgate.v02.0056 F2-1: the 지시 AI row — a RUN card (Graph) whose instruction is used (the value shown). */
const instructionAiShown = computed(() => {
  const shownKind = kind.value
  return source.value === 'card' && shownKind !== 'plan' && cardSettingsInstructionAiShown(shownKind, cardSettingsValue(card.node.value, card.pending.value, 'instruction'))
})

/**
 * flowgate.v02.0144 T-B (0003-NR §4.2a(6)(7)): the older AI form (지시 AI row, 실행 설정 block, instruction review block) is
 * drawn only for a Graph card whose settings answer has come without AI roles (`ai_roles` null or missing). Before
 * the answer (loading, a card just placed) none of it is drawn. the earlier change: a re-read after the settings
 * context moved keeps the last answer drawn until the new one comes (useCardSettings `identity`).
 */
const legacyAiShown = computed(() => source.value === 'card' && card.node.value !== null && !card.node.value.aiRoles)

/**
 * Why the server refused the field's last change (the ! icon's tooltip), or null. the earlier change F2-1: on the
 * 지시 AI the server's own message (x-locale) follows the code's sentence (cardSettingsFailureText).
 */
function failureOf(field: CardSettingsField): string | null {
  if (source.value === 'card') {
    const last = card.failure.value
    return last && last.field === field ? cardSettingsFailureText(field, t(k(cardSettingsFailureKey(last.kind, last.reason))), last.message) : null
  }
  const last = sequence.failure.value
  return last && SEQUENCE_FIELD[field] === last.field ? t(k(last.key)) : null
}

const RUN_BLOCK_FIELDS: readonly InspectorRunSettingsField[] = ['run_ai', 'restart', 'review_ai', 'review_count', 'time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'review_basis', 'after_review_exhausted']

function fieldLabel(field: CardSettingsField): string {
  return field === 'after_review_exhausted' ? t(k('after_review_exhausted.label')) : t(runKey(field))
}

/** the WP card names its run AI task AI; the other cards keep the common names. */
const runLabels = computed<Partial<Record<InspectorRunSettingsField, string>>>(() => ({ after_review_exhausted: t(k('after_review_exhausted.label')), ...(kind.value === 'plan' ? { run_ai: t(k('plan.run_ai')) } : {}), ...(kind.value === 'test' ? { run_ai: t(k('test_zone.work_ai')) } : {}) }))

const runFields = computed<InspectorRunSettingsFields>(() => {
  const out: Partial<Record<InspectorRunSettingsField, InspectorRunSettingsFields[InspectorRunSettingsField]>> = {}
  const shown = kind.value === 'test' ? CARD_SETTINGS_FIELDS.test : RUN_BLOCK_FIELDS
  for (const name of RUN_BLOCK_FIELDS) {
    if (!shown.includes(name)) continue
    if (name === 'after_review_exhausted' && !card.node.value?.fields.after_review_exhausted) continue
    if (card.node.value?.aiRoles && (name === 'run_ai' || name === 'review_ai')) continue
    // flowgate.v02test.0053 0003-T: a card the server gives no 검증 option (a plan card, a v0.1 sequence row) draws none.
    if ((name === 'verify_max_runs' || name === 'verify_run_sec') && (kind.value !== 'run' || source.value !== 'card' || !card.node.value?.fields[name])) continue
    const view = views.value[name]
    out[name] = {
      value: view.value,
      // the legacy block offers the presets only: the number box of 사용자 정의 lives in the AI tab's ⚙ window
      options: view.options.filter((option) => option.value !== VERIFY_CUSTOM).map((option) => ({ value: option.value, label: labelOf(option) })),
      disabled: view.disabled,
      reason: view.reason ? t(k(view.reason)) : planHint(name),
      failure: failureOf(name),
      // flowgate.v02test.0081: the time settings are [number][unit] boxes over seconds
      ...(cardSettingsIsDurationField(name) ? { duration: { min: DURATION_RANGE[name][0], max: DURATION_RANGE[name][1] } } : {}),
    }
  }
  return out
})

/** flowgate.v02.0083 WP-4 — a WP card's 검수 횟수 says how a person's WP is reviewed (once per submission). */
function planHint(name: InspectorRunSettingsField): string | null {
  return kind.value === 'plan' && name === 'review_count' ? t(k('plan.review_count_hint')) : null
}

function onChange(field: CardSettingsField, text: string) {
  if (views.value[field].disabled) return
  if (source.value === 'card') {
    const value = field === 'instruction_review_ai' ? text || null : cardSettingsValueOf(field, text)
    if (value !== undefined) void card.change(field, value)
    return
  }
  const mapped = SEQUENCE_FIELD[field]
  if (mapped) void sequence.change(mapped, text)
}

/**
 * a select's options on the AI tab. the earlier change B: the two review counts offer the
 * server's choices up to its effective maximum (안 함 · 1 time … n times), without "until it passes" (-1); a stored value
 * outside them stays shown so nothing is changed by opening the card.
 */
function optionsOf(field: CardSettingsField) {
  const view = views.value[field]
  const counted = field === 'review_count' || field === 'instruction_review_count' || field === 'case_review_count'
  return (counted ? visibleReviewCountOptions(view.options, view.value) : view.options)
    .map(option => ({ value: option.value, label: labelOf(option) }))
}

/**
 * Why the field is off (its label's tooltip), or the WP card's 검수 횟수 tooltip. flowgate.v02gui.0029 (0003-CH): what
 * when the review limit is exhausted does (for the chosen value) and that instruction review follows it are their labels' tooltips — never a line
 * drawn in the ⚙ window.
 */
function hintOf(field: CardSettingsField): string | null {
  const reason = views.value[field].reason
  if (reason) return t(k(reason))
  if (field === 'after_review_exhausted') return t(k(`after_review_exhausted.${views.value.after_review_exhausted.value === 'stop' ? 'stop' : 'continue'}_hint`))
  if (field === 'instruction_review_count') return t(k('after_review_exhausted.instruction_hint'))
  if (field === 'verify_max_runs') return t(k('verify.max_runs_hint'))
  if (field === 'verify_run_sec') return t(k('verify.run_sec_hint'))
  if (field === 'time_limit_sec') return t(k('time.time_limit_hint'))
  if (field === 'auto_case_timeout_sec') return t(k('test_time.auto_case_hint'))
  if (field === 'ai_judge_mode') return t(k(`test_time.mode_${views.value.ai_judge_mode.value === 'fixed' ? 'fixed' : 'case_count'}_hint`))
  if (field === 'ai_judge_run_sec') return t(k('test_time.run_hint'))
  if (field === 'ai_judge_runs') return t(k('test_time.runs_hint'))
  return field === 'review_count' ? planHint('review_count') : null
}

/**
 * flowgate.v02test.0053 0003-T (1-A): a 검증 option's 사용자 정의 — picking that entry of the combo opens a number box beside it
 * (the typed text per field, closed once a value is saved or another entry is picked). Only a whole number inside the
 * option's range is sent (count 1 or more, minutes 1..30); anything else keeps the box open, marked, and sends nothing.
 */
const verifyCustom = ref<Partial<Record<CardSettingsField, string>>>({})
const verifyCustomShown = (field: CardSettingsField) => cardSettingsIsVerifyField(field) && field in verifyCustom.value
const verifyCustomText = (field: CardSettingsField) => verifyCustom.value[field] ?? ''
const verifyCustomRange = (field: CardSettingsField): readonly [number, number | null] => (cardSettingsIsVerifyField(field) ? VERIFY_RANGE[field] : [0, 0])
const verifyCustomInvalid = (field: CardSettingsField) => cardSettingsIsVerifyField(field) && verifyCustomText(field) !== '' && cardSettingsVerifyCustomValue(field, verifyCustomText(field)) === undefined
/** The combo shows 사용자 정의 while its box is open, else the field's value. */
const selectValue = (field: CardSettingsField) => (verifyCustomShown(field) ? VERIFY_CUSTOM : views.value[field].value)
function closeVerifyCustom(field: CardSettingsField) {
  const next = { ...verifyCustom.value }
  delete next[field]
  verifyCustom.value = next
}
function onVerifyPick(field: CardSettingsField, text: string) {
  if (text === VERIFY_CUSTOM) {
    verifyCustom.value = { ...verifyCustom.value, [field]: views.value[field].value }
    return
  }
  closeVerifyCustom(field)
  onChange(field, text)
}
function onVerifyCustomInput(field: CardSettingsField, text: string) {
  verifyCustom.value = { ...verifyCustom.value, [field]: text }
}
function commitVerifyCustom(field: CardSettingsField) {
  if (!cardSettingsIsVerifyField(field) || !verifyCustomShown(field)) return
  const value = cardSettingsVerifyCustomValue(field, verifyCustomText(field))
  if (value === undefined) return
  closeVerifyCustom(field)
  onChange(field, String(value))
}

function onAiChange(field: CardSettingsField, text: string) {
  if (cardSettingsIsVerifyField(field)) return onVerifyPick(field, text)
  if (instructionHeld.value && (field === 'instruction_review_ai' || field === 'instruction_review_count')) return
  onChange(field, text)
}

function reload() {
  void (source.value === 'card' ? card.reload() : sequence.reload())
}
</script>

<style scoped src="./settingsTab.css"></style>
