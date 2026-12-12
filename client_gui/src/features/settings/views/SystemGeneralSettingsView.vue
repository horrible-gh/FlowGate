<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="general" />
    </template>

    <section class="fgs-panel" data-panel="system-general">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="gear" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.general') }}</h2>
        </div>
      </div>

      <div class="fgs-panel-body">
        <!-- Storage Root: GET /system/storage-root, read-only -->
        <div class="fgs-sec" data-card="storage-root">
          <div class="fgs-sec-head">
            <h3>{{ t('gui.settings.general.root.title') }}</h3>
          </div>
          <div class="fgs-rows">
            <div v-if="rootLoading" class="fgs-row"><LoadingState inline size="sm" :label="t('gui.common.loading')" /></div>
            <div v-else-if="rootError" class="fgs-row">
              <ErrorState compact :title="t('gui.settings.general.errors.root_failed')" :message="rootError" data-testid="root-error">
                <template #action>
                  <Button variant="secondary" @click="loadRoot">{{ t('gui.common.retry') }}</Button>
                </template>
              </ErrorState>
            </div>
            <template v-else-if="root">
              <div class="fgs-row">
                <div class="fgs-row-label"><strong>{{ t('gui.settings.general.root.effective') }}</strong></div>
                <div class="fgs-row-ctrl fgs-mono" data-testid="root-effective">{{ root.effective_value }}</div>
              </div>
              <div class="fgs-row">
                <div class="fgs-row-label"><strong>{{ t('gui.settings.general.root.configured') }}</strong></div>
                <div class="fgs-row-ctrl fgs-mono" data-testid="root-configured">{{ root.configured_value ?? t('gui.settings.general.root.unset') }}</div>
              </div>
              <div v-if="root.env_override" class="fgs-row sub">
                <span class="fgs-hint" data-testid="root-env-override"><SettingsIcon name="info" size="sm" />{{ t('gui.settings.general.root.env_override') }}</span>
              </div>
            </template>
            <!-- F127-2: the storage folder used to be edited on 서버 시작 설정 as well; now it is only here. -->
            <!-- Its read is reported on its own (error + retry), apart from the storage-root read above. -->
            <StartupLoadState :keys="FOLDERS" :auto="auto" />
            <StartupSettingRows :keys="FOLDERS" :auto="auto" />
          </div>
        </div>

        <div v-if="settingsLoading" class="fgs-rows"><div class="fgs-row"><LoadingState inline size="sm" :label="t('gui.common.loading')" /></div></div>
        <div v-else-if="settingsError" class="fgs-rows">
          <div class="fgs-row">
            <ErrorState compact :title="t('gui.settings.general.errors.settings_failed')" :message="settingsError" data-testid="settings-error">
              <template #action>
                <Button variant="secondary" @click="loadSettings">{{ t('gui.common.retry') }}</Button>
              </template>
            </ErrorState>
          </div>
        </div>
        <template v-else>
          <!-- Flow work folder: flow_work_dir only (v02test.0186 F186-5). The value names the `work` folder itself;
               blank means the server default, which the field then shows. -->
          <div class="fgs-sec" data-card="flow-work">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.flow_work.title') }}</h3></div>
            <div class="fgs-rows">
              <div v-if="workConfirmed === null" class="fgs-row sub">
                <span class="fgs-error" data-testid="flow-work-missing">{{ t('gui.settings.general.errors.bad_response') }}</span>
              </div>
              <div v-else class="fgs-row">
                <div class="fgs-row-label">
                  <label for="sys-flow-work-dir">{{ t('gui.settings.general.flow_work.label') }}</label>
                </div>
                <div class="fgs-row-ctrl">
                  <span v-if="workSaved && !workDirty && !workError" class="fgs-muted" data-testid="flow-work-saved">{{ t('gui.settings.saved') }}</span>
                  <input
                    id="sys-flow-work-dir"
                    v-model="workValue"
                    class="fgs-input path fgs-mono"
                    :class="{ dirty: workDirty }"
                    :placeholder="FLOW_WORK_DIR_DEFAULT"
                    autocomplete="off"
                    spellcheck="false"
                    :disabled="workSaving"
                    data-testid="flow-work-value"
                  />
                  <button
                    type="button"
                    class="fgs-btn pri"
                    :disabled="!workCanSave"
                    data-testid="flow-work-save"
                    @click="saveWork"
                  >{{ workSaving ? t('gui.settings.saving') : t('gui.settings.general.save') }}</button>
                </div>
              </div>
              <div v-if="workError" class="fgs-row sub">
                <span class="fgs-error" role="alert" data-testid="flow-work-error">{{ workError }}</span>
              </div>
            </div>
          </div>

          <!-- Scratch retention period: scratch_ttl_value + scratch_ttl_unit, both in one PATCH -->
          <div class="fgs-sec" data-card="scratch">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.scratch.title') }}</h3></div>
            <div class="fgs-rows">
              <div class="fgs-row">
                <div class="fgs-row-label">
                  <label for="sys-scratch-value">{{ t('gui.settings.general.scratch.label') }}</label>
                </div>
                <div class="fgs-row-ctrl">
                  <span v-if="scratchSaved && !scratchDirty && !scratchError" class="fgs-muted" data-testid="scratch-saved">{{ t('gui.settings.saved') }}</span>
                  <input
                    id="sys-scratch-value"
                    v-model="scratchValue"
                    class="fgs-input num"
                    :class="{ dirty: scratchDirty }"
                    inputmode="numeric"
                    autocomplete="off"
                    :disabled="scratchSaving"
                    data-testid="scratch-value"
                  />
                  <select v-model="scratchUnit" class="fgs-input unit" :aria-label="t('gui.settings.general.scratch.unit')" :disabled="scratchSaving" data-testid="scratch-unit">
                    <option v-for="unit in SCRATCH_UNITS" :key="unit" :value="unit">{{ t(`gui.settings.general.scratch.units.${unit}`) }}</option>
                  </select>
                  <button
                    type="button"
                    class="fgs-btn pri"
                    :disabled="!scratchCanSave"
                    data-testid="scratch-save"
                    @click="saveScratch"
                  >{{ scratchSaving ? t('gui.settings.saving') : t('gui.settings.general.save') }}</button>
                </div>
              </div>
              <div v-if="scratchDirty && scratchProblem" class="fgs-row sub">
                <span class="fgs-error" data-testid="scratch-invalid">{{ scratchProblem }}</span>
              </div>
              <div v-if="scratchError" class="fgs-row sub">
                <span class="fgs-error" role="alert" data-testid="scratch-error">{{ scratchError }}</span>
              </div>
            </div>
          </div>

          <!-- Attachment upload limit: attach_upload_max_mb only (MB per file, applies without a restart).
               Leaving the field, Enter or Save turns the input into a whole number in range (no range message). -->
          <div class="fgs-sec" data-card="attach-upload">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.attach_upload.title') }}</h3></div>
            <div class="fgs-rows">
              <div v-if="attachConfirmed === null" class="fgs-row sub">
                <span class="fgs-error" data-testid="attach-upload-missing">{{ t('gui.settings.general.errors.bad_response') }}</span>
              </div>
              <div v-else class="fgs-row">
                <div class="fgs-row-label">
                  <label for="sys-attach-upload-mb">{{ t('gui.settings.general.attach_upload.label') }}</label>
                </div>
                <div class="fgs-row-ctrl">
                  <span v-if="attachSaved && !attachDirty && !attachError" class="fgs-muted" data-testid="attach-upload-saved">{{ t('gui.settings.saved') }}</span>
                  <input
                    id="sys-attach-upload-mb"
                    v-model="attachValue"
                    class="fgs-input num"
                    :class="{ dirty: attachDirty }"
                    inputmode="numeric"
                    autocomplete="off"
                    :disabled="attachSaving"
                    data-testid="attach-upload-value"
                    @blur="fixAttachInput"
                    @keydown.enter.prevent="fixAttachInput"
                  />
                  <button
                    type="button"
                    class="fgs-btn pri"
                    :disabled="!attachCanSave"
                    data-testid="attach-upload-save"
                    @click="saveAttach"
                  >{{ attachSaving ? t('gui.settings.saving') : t('gui.settings.general.save') }}</button>
                </div>
              </div>
              <div v-if="attachError" class="fgs-row sub">
                <span class="fgs-error" role="alert" data-testid="attach-upload-error">{{ attachError }}</span>
              </div>
            </div>
          </div>
        </template>

        <!-- System default limits for AI attachment approval requests (inherited unless the project overrides them). -->
        <AttachmentRequestSettingsCard scope="system" />
      </div>
    </section>

    <!-- Unsaved changes guard: continuing to edit cancels navigation and sends no requests -->
    <ModalShell :open="leaveOpen" size="sm" :aria-label="t('gui.settings.general.leave.title')" @close="answerLeave(false)">
      <div class="confirm" data-testid="leave-confirm">
        <div class="conf-ico warn"><SettingsIcon name="alert" size="xl" /></div>
        <div class="conf-who">{{ t('gui.settings.general.leave.title') }}</div>
        <p class="conf-text">{{ t('gui.settings.general.leave.unsaved') }}</p>
        <p v-if="scratchSaving || attachSaving || workSaving" class="conf-text fgs-muted" data-testid="leave-saving">{{ t('gui.settings.general.leave.saving') }}</p>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" data-testid="leave-stay" @click="answerLeave(false)">{{ t('gui.settings.general.leave.stay') }}</button>
          <button type="button" class="fgs-btn danger" data-testid="leave-discard" @click="answerLeave(true)">{{ t('gui.settings.general.leave.discard') }}</button>
        </div>
      </template>
    </ModalShell>
  </SettingsShell>
</template>

<script setup lang="ts">
// 시스템 › 일반 (flowgate.v02.0076 T#3, D §2.5). Only the existing contracts:
//
// - Storage Root: GET /system/storage-root — the stored value, the effective Root and whether
//   FLOWGATE_STORAGE_DIR overrides it (where it comes from is not shown since F162-4). Read only: no input, no save, no move, and
//   storage_root never goes into a PATCH. /system/settings/storage-root (a different contract with
//   other field names) is not used, not even as a fallback.
// - Scratch retention period and the attachment upload limit come from the rows of GET /system/settings and
//   are separate saves on PATCH /system/settings:
//   · Scratch: scratch_ttl_value and scratch_ttl_unit together, as strings, in ONE request — the
//     server validates the pair and writes it in one store transaction (V13 checked the deployment
//     store rolls both keys back). Never split into two PATCHes, never converted to minutes.
//   · Attachment upload limit (v02test.0162 F162-4): attach_upload_max_mb alone, MB per file, 1~100. It replaced
//     the AI attachment read limit (attach_read_max_mb, gone: an AI reads up to this limit). The input is turned
//     into a whole number in range when the field is left, on Enter and on Save (over 100 → 100, not a number
//     or 0 and below → 1); no range message is shown. The server applies the same rule and its answer fills
//     the field again.
//   · The AI iteration limit is no longer edited here (v02test.0096 F96-11): the max repeat count is a personal
//     setting only (⚙ AI tab, /me/ai-preferences, 1~30).
//   · The title AI is no longer edited here (v02test.0096 F96-13): it is a personal setting only (⚙ settings › AI tab,
//     /me/ai-preferences). The server's ai_title_provider stays as stored ('executor') and is not touched.
//   · Flow work folder (v02test.0186 F186-5): flow_work_dir alone, the path of the `work` folder itself (test/flow,
//     test/line/NN, test/run/<run> below it are made without a setting). A blank stored value means the default
//     FLOW_WORK_DIR_DEFAULT, which GET answers and the field shows. Clearing the field and saving sends a blank value
//     (the stored one is cleared); a blank field over an already default value is not a change. No restart needed.
// The screen carries no explanatory text, range or default (F162-4); the 재시작 필요 tags and the one-line
// environment variable notice stay.
// A save is complete only when the PATCH answer carries the value(s) (Scratch: exactly the sent pair; the
// upload limit: the server's corrected value, which then fills the field) AND a re-read GET agrees; otherwise
// an error is shown. Invalid Scratch input is never sent.
// The Saved notice belongs to the value that was saved: editing again takes it away.
// Unsaved changes guard (D §3.2): while an editor holds an unsaved input or a save is still out, leaving
// by the app (another route) asks first and a refresh / tab close gets the browser's own question.
// It never holds the screen once the session or the administrator role is gone (sign-out, a lost
// token, the role taken away): those moves go through at once (../components/useUnsavedLeaveGuard,
// shared with System Agent since the earlier implementation).
// F127-2: the 저장 위치 card also carries the start-time storage folder (one place now, it used to be on
// 서버 시작 설정 too) and the 설계 재열기 폴더, both saved to the system environment and tagged 재시작 필요
// (StartupSettingRows; drawn only for someone who may change System settings).
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AttachmentRequestSettingsCard from '../components/AttachmentRequestSettingsCard.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import StartupLoadState from '../components/StartupLoadState.vue'
import StartupSettingRows from '../components/StartupSettingRows.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import { useUnsavedLeaveGuard } from '../components/useUnsavedLeaveGuard'
import { getSystemSettings, getSystemStorageRoot, saveAttachUploadMaxMb, saveFlowWorkDir, saveScratchRetention } from '../api'
import type { ScratchUnit, SystemSettingRow, SystemStorageRoot } from '../types'

const SCRATCH_UNITS: readonly ScratchUnit[] = ['minute', 'hour', 'day']
const MINUTES_PER_UNIT: Record<ScratchUnit, bigint> = { minute: 1n, hour: 60n, day: 1440n }
// The server turns the pair into a Python timedelta(minutes=…); beyond 999999999 days it overflows
// and answers 422 "too large". The same bound here keeps such a pair from being sent at all.
const MAX_SCRATCH_MINUTES = 999999999n * 1440n + 1439n
const ATTACH_UPLOAD_MIN_MB = 1
const ATTACH_UPLOAD_MAX_MB = 100
const ATTACH_UPLOAD_KEY = 'attach_upload_max_mb'
const FLOW_WORK_DIR_KEY = 'flow_work_dir'
/** The server's DEFAULT_FLOW_WORK_DIR (infra/storage/paths.py): what a blank or missing stored value means. */
const FLOW_WORK_DIR_DEFAULT = '${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work'
/** Start-time folders shown in the 저장 위치 card (F127-2), tagged 재시작 필요. */
const FOLDERS = ['storage_dir', 'design_reopen_dir'] as const

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

// ── 저장 Root ──
const root = ref<SystemStorageRoot | null>(null)
const rootLoading = ref(true)
const rootError = ref('')

function isRoot(body: unknown): body is SystemStorageRoot {
  const b = body as Partial<SystemStorageRoot> | null
  return !!b && typeof b.effective_value === 'string' && typeof b.effective_source === 'string'
    && typeof b.env_override === 'boolean' && (b.configured_value === null || typeof b.configured_value === 'string')
}

async function loadRoot() {
  rootLoading.value = true
  rootError.value = ''
  try {
    const body = await getSystemStorageRoot()
    if (!isRoot(body)) throw new Error(t('gui.settings.general.errors.bad_response'))
    root.value = body
  } catch (err) {
    root.value = null
    rootError.value = err instanceof Error ? err.message : String(err)
  } finally {
    rootLoading.value = false
  }
}


// ── settings rows ──
const settingsLoading = ref(true)
const settingsError = ref('')

interface Pair { value: string; unit: string }

function rowValue(rows: SystemSettingRow[] | undefined, key: string): string | null {
  const row = Array.isArray(rows) ? rows.find((r) => r?.setting_key === key) : undefined
  return row && typeof row.setting_value === 'string' ? row.setting_value : null
}

function scratchIn(rows: SystemSettingRow[] | undefined): Pair | null {
  const value = rowValue(rows, 'scratch_ttl_value')
  const unit = rowValue(rows, 'scratch_ttl_unit')
  return value === null || unit === null ? null : { value, unit }
}

/** Load the editors from one GET; a missing scratch row is a failed load, not a default. */
async function loadSettings() {
  settingsLoading.value = true
  settingsError.value = ''
  try {
    const rows = await getSystemSettings()
    const scratch = scratchIn(rows)
    if (!scratch) throw new Error(t('gui.settings.general.errors.bad_response'))
    scratchConfirmed.value = scratch
    scratchValue.value = scratch.value
    scratchUnit.value = scratch.unit
    // Its own editor: a server without this row only disables this card, not the others.
    const attach = rowValue(rows, ATTACH_UPLOAD_KEY)
    attachConfirmed.value = attach
    attachValue.value = attach ?? ''
    // Its own editor too: a server without the row only disables this card.
    const work = workIn(rows)
    workConfirmed.value = work
    workValue.value = work ?? ''
  } catch (err) {
    settingsError.value = err instanceof Error ? err.message : String(err)
  } finally {
    settingsLoading.value = false
  }
}

// ── Scratch retention period ──
const scratchConfirmed = ref<Pair | null>(null)
const scratchValue = ref('')
const scratchUnit = ref('')
const scratchSaving = ref(false)
const scratchError = ref('')
const scratchSaved = ref(false)

const scratchDirty = computed(() =>
  !!scratchConfirmed.value
  && (scratchValue.value.trim() !== scratchConfirmed.value.value || scratchUnit.value !== scratchConfirmed.value.unit))

/** The server's own rule (scratch_retention.parse): a positive integer, minute/hour/day, no overflow. */
const scratchProblem = computed(() => {
  const value = scratchValue.value.trim()
  if (!/^[1-9][0-9]*$/.test(value)) return t('gui.settings.general.scratch.invalid_value')
  if (!(SCRATCH_UNITS as readonly string[]).includes(scratchUnit.value)) return t('gui.settings.general.scratch.invalid_unit')
  if (BigInt(value) * MINUTES_PER_UNIT[scratchUnit.value as ScratchUnit] > MAX_SCRATCH_MINUTES) {
    return t('gui.settings.general.scratch.too_large')
  }
  return ''
})

const scratchCanSave = computed(() => scratchDirty.value && !scratchProblem.value && !scratchSaving.value)

async function saveScratch() {
  if (!scratchCanSave.value) return
  const value = scratchValue.value.trim()
  const unit = scratchUnit.value as ScratchUnit
  scratchSaving.value = true
  scratchError.value = ''
  scratchSaved.value = false
  try {
    const answered = scratchIn(await saveScratchRetention(value, unit))
    if (!answered || answered.value !== value || answered.unit !== unit) {
      scratchError.value = t('gui.settings.general.errors.unconfirmed')
      await rereadScratch()
      return
    }
    const reread = await rereadScratch()
    if (!reread || reread.value !== value || reread.unit !== unit) {
      scratchError.value = t('gui.settings.general.errors.reread_mismatch')
      return
    }
    scratchSaved.value = true
  } catch (err) {
    scratchError.value = err instanceof Error ? err.message : String(err)
  } finally {
    scratchSaving.value = false
  }
}

/** Re-read after a save; the stored pair becomes the confirmed one, the input is left as typed. */
async function rereadScratch(): Promise<Pair | null> {
  try {
    const pair = scratchIn(await getSystemSettings())
    if (pair) scratchConfirmed.value = pair
    return pair
  } catch {
    return null
  }
}

// ── Attachment upload limit (MB per file) ──
const attachConfirmed = ref<string | null>(null)
const attachValue = ref('')
const attachSaving = ref(false)
const attachError = ref('')
const attachSaved = ref(false)

const attachDirty = computed(() => attachConfirmed.value !== null && attachValue.value.trim() !== attachConfirmed.value)

/**
 * The server's own rule, stored as a whole number: any number over the maximum → the maximum (100.5 → 100);
 * not a number, 0 and below, or a fraction within the range → the minimum.
 */
function fixAttach(text: string): string {
  const value = text.trim()
  if (!/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$/.test(value)) return String(ATTACH_UPLOAD_MIN_MB)
  const number = Number(value)
  if (number > ATTACH_UPLOAD_MAX_MB) return String(ATTACH_UPLOAD_MAX_MB)
  if (number < ATTACH_UPLOAD_MIN_MB || !Number.isInteger(number)) return String(ATTACH_UPLOAD_MIN_MB)
  return String(number)
}

/** Leaving the field, Enter and Save put the corrected number into the field (nothing is sent by this). */
function fixAttachInput() {
  if (attachConfirmed.value === null || attachSaving.value) return
  const fixed = fixAttach(attachValue.value)
  if (fixed !== attachValue.value) attachValue.value = fixed
}

const attachCanSave = computed(() => attachDirty.value && !attachSaving.value)

async function saveAttach() {
  if (!attachCanSave.value) return
  fixAttachInput()
  if (!attachDirty.value) return // e.g. "020" is the stored 20: nothing to send
  const value = attachValue.value
  attachSaving.value = true
  attachError.value = ''
  attachSaved.value = false
  try {
    const answered = rowValue(await saveAttachUploadMaxMb(value), ATTACH_UPLOAD_KEY)
    if (answered === null) {
      attachError.value = t('gui.settings.general.errors.unconfirmed')
      await rereadAttach()
      return
    }
    // The server corrects by the same rule and answers the stored value: the field shows that value.
    attachValue.value = answered
    const reread = await rereadAttach()
    if (reread !== answered) {
      attachError.value = t('gui.settings.general.errors.reread_mismatch')
      return
    }
    attachSaved.value = true
  } catch (err) {
    attachError.value = err instanceof Error ? err.message : String(err)
  } finally {
    attachSaving.value = false
  }
}

async function rereadAttach(): Promise<string | null> {
  try {
    const value = rowValue(await getSystemSettings(), ATTACH_UPLOAD_KEY)
    if (value !== null) attachConfirmed.value = value
    return value
  } catch {
    return null
  }
}

// ── Flow work folder ──
const workConfirmed = ref<string | null>(null)
const workValue = ref('')
const workSaving = ref(false)
const workError = ref('')
const workSaved = ref(false)

/** A blank value means the default: the effective folder. */
const effectiveWork = (value: string) => value.trim() || FLOW_WORK_DIR_DEFAULT

/** The flow_work_dir row as the effective folder; null when the server has no such row. */
function workIn(rows: SystemSettingRow[] | undefined): string | null {
  const value = rowValue(rows, FLOW_WORK_DIR_KEY)
  return value === null ? null : effectiveWork(value)
}

const workDirty = computed(() => workConfirmed.value !== null && effectiveWork(workValue.value) !== workConfirmed.value)
const workCanSave = computed(() => workDirty.value && !workSaving.value)

async function saveWork() {
  if (!workCanSave.value) return
  const value = workValue.value.trim()
  const expected = effectiveWork(value)
  workSaving.value = true
  workError.value = ''
  workSaved.value = false
  try {
    if (rowValue(await saveFlowWorkDir(value), FLOW_WORK_DIR_KEY) === null) {
      workError.value = t('gui.settings.general.errors.unconfirmed')
      await rereadWork()
      return
    }
    // A cleared field shows the default it now means.
    workValue.value = expected
    const reread = await rereadWork()
    if (reread !== expected) {
      workError.value = t('gui.settings.general.errors.reread_mismatch')
      return
    }
    workSaved.value = true
  } catch (err) {
    workError.value = err instanceof Error ? err.message : String(err)
  } finally {
    workSaving.value = false
  }
}

async function rereadWork(): Promise<string | null> {
  try {
    const value = workIn(await getSystemSettings())
    if (value !== null) workConfirmed.value = value
    return value
  } catch {
    return null
  }
}

// A success notice is for the value that was saved, not for what is typed afterwards.
watch([scratchValue, scratchUnit], () => {
  scratchSaved.value = false
})
watch(attachValue, () => {
  attachSaved.value = false
})
watch(workValue, () => {
  workSaved.value = false
})

// ── Unsaved changes guard ──
const unsaved = computed(() =>
  scratchDirty.value || attachDirty.value || workDirty.value
  || scratchSaving.value || attachSaving.value || workSaving.value)
const { open: leaveOpen, answer: answerLeave } = useUnsavedLeaveGuard(() => unsaved.value)

onMounted(() => {
  void loadRoot()
  void loadSettings()
})
</script>

<style scoped>
.fgs-input.num {
  width: 110px;
}

.fgs-input.unit {
  width: 100px;
}

.fgs-input.path {
  width: min(560px, 100%);
}

.confirm {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 10px 0 4px;
  text-align: center;
}

.conf-ico {
  width: 64px;
  height: 64px;
  border-radius: 18px;
  display: grid;
  place-items: center;
}

.conf-ico.warn { background: #2a210e; color: #e2c76f; }

.conf-who {
  font-size: 15px;
  font-weight: 700;
}

.conf-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
}
</style>
