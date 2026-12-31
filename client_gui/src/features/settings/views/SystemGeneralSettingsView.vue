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
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body general-body">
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
            <!-- the storage folder used to be edited on Server startup settings as well; now it is only here. -->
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
          <!-- Flow work folder: flow_work_dir only. The value names the `work` folder itself;
               blank means the server default, which the line then shows. As wide as the storage folder line. -->
          <div class="fgs-sec" data-card="flow-work">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.flow_work.title') }}</h3></div>
            <div class="fgs-rows">
              <div v-if="workStored === null" class="fgs-row sub">
                <span class="fgs-error" data-testid="flow-work-missing">{{ t('gui.settings.general.errors.bad_response') }}</span>
              </div>
              <AutoSettingRow
                v-else
                :name="FLOW_WORK_DIR_KEY"
                kind="text"
                wide
                :label="t('gui.settings.general.flow_work.label')"
                :model-value="workStored"
                :default-value="FLOW_WORK_DIR_DEFAULT"
                :fix="fixWork"
                :disabled="!!saving[FLOW_WORK_DIR_KEY]"
                :hold-input="!!holding[FLOW_WORK_DIR_KEY]"
                :server-problem="lineError[FLOW_WORK_DIR_KEY] ?? ''"
                @commit="(value) => saveWork(String(value))"
              />
            </div>
          </div>

          <!-- Scratch retention period: scratch_ttl_value + scratch_ttl_unit, both in one PATCH, in the unit chosen.
               A stored pair the server would not accept stays editable: its rule is shown on the line until a valid
               pair (or ↺, 1 day) is saved. -->
          <div class="fgs-sec" data-card="scratch">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.scratch.title') }}</h3></div>
            <div class="fgs-rows">
              <AutoSettingRow
                v-if="scratchStored"
                :name="SCRATCH_LINE"
                kind="number"
                :label="t('gui.settings.general.scratch.label')"
                :model-value="scratchModel"
                :unit="scratchStored.unit"
                :default-value="SCRATCH_DEFAULT_MINUTES"
                :units="scratchUnits"
                :check="scratchCheck"
                :disabled="!!saving[SCRATCH_LINE]"
                :hold-input="!!holding[SCRATCH_LINE]"
                :server-problem="lineError[SCRATCH_LINE] || scratchStoredProblem"
                @commit="(value, unit) => saveScratch(Number(value), unit ?? '')"
              />
            </div>
          </div>

          <!-- Attachment upload limit: attach_upload_max_mb only (MB per file, applies without a restart).
               Leaving the field or Enter turns the input into a whole number in range (no range message) and saves it. -->
          <div class="fgs-sec" data-card="attach-upload">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.attach_upload.title') }}</h3></div>
            <div class="fgs-rows">
              <div v-if="attachStored === null" class="fgs-row sub">
                <span class="fgs-error" data-testid="attach-upload-missing">{{ t('gui.settings.general.errors.bad_response') }}</span>
              </div>
              <AutoSettingRow
                v-else
                :name="ATTACH_UPLOAD_KEY"
                kind="number"
                :label="t('gui.settings.general.attach_upload.label')"
                :model-value="attachStored"
                :default-value="ATTACH_UPLOAD_DEFAULT_MB"
                :fix="fixAttach"
                :disabled="!!saving[ATTACH_UPLOAD_KEY]"
                :hold-input="!!holding[ATTACH_UPLOAD_KEY]"
                :server-problem="lineError[ATTACH_UPLOAD_KEY] ?? ''"
                @commit="(value) => saveAttach(Number(value))"
              />
            </div>
          </div>

          <!-- Test images: test_image_format only (how a new test evidence image is stored, applies without a restart). -->
          <div class="fgs-sec" data-card="test-image">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.general.test_image.title') }}</h3></div>
            <div class="fgs-rows">
              <div v-if="testImageStored === null" class="fgs-row sub">
                <span class="fgs-error" data-testid="test-image-missing">{{ t('gui.settings.general.errors.bad_response') }}</span>
              </div>
              <AutoSettingRow
                v-else
                :name="TEST_IMAGE_KEY"
                kind="select"
                :label="t('gui.settings.general.test_image.label')"
                :model-value="testImageStored"
                :default-value="TEST_IMAGE_DEFAULT"
                :options="testImageOptions"
                :disabled="!!saving[TEST_IMAGE_KEY]"
                :server-problem="lineError[TEST_IMAGE_KEY] ?? ''"
                @commit="(value) => saveTestImage(value as TestImageFormat)"
              />
            </div>
          </div>
        </template>

        <!-- System default limits for AI attachment approval requests (inherited unless the project overrides them). -->
        <AttachmentRequestSettingsCard scope="system" />
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › General. Only the existing contracts:
//
// - Storage Root: GET /system/storage-root — the stored value, the effective Root and whether
//   FLOWGATE_STORAGE_DIR overrides it (the source is not shown). Read only: no input, no save, no move, and
//   storage_root never goes into a PATCH. /system/settings/storage-root (a different contract with
//   other field names) is not used, not even as a fallback.
// - Flow work folder, Scratch retention period and the attachment upload limit come from the rows of GET /system/settings,
//   each drawn as one auto-saving line (AutoSettingRow): no save button, a value is saved when
//   the field is left or Enter is pressed (the Scratch unit at once when it is chosen), and ↺ is there while the
//   value differs from its default. They are separate saves on PATCH /system/settings:
//   · Scratch: scratch_ttl_value and scratch_ttl_unit together, as strings, in ONE request — the
//     server validates the pair and writes it in one store transaction (V13 checked the deployment
//     store rolls both keys back). Never split into two PATCHes. The line shows the stored pair in its own unit
//     (120 minute stays 120 minute) and a save sends the typed value in the chosen unit as it is. A value that breaks
//     the server's rule (scratch_retention.parse: digits not starting with 0, minute/hour/day, no overflow) is shown
//     on the line with the old messages and never sent ("06" is refused, not read as 6). A stored pair that breaks
//     the rule (unit week) stays on the line with that message, so a valid pair or ↺ (1 day) can be saved over it.
//   · Attachment upload limit: attach_upload_max_mb alone, MB per file, 1~100. It replaced
//     the AI attachment read limit (attach_read_max_mb, gone: an AI reads up to this limit). The input is turned
//     into a whole number in range before it is saved (over 100 → 100, not a number or 0 and below → 1); no range
//     message is shown. The server applies the same rule and its answer fills the field again.
//   · Test images: test_image_format alone, one of TEST_IMAGE_FORMATS, saved at once when chosen. It applies to test
//     evidence images stored from then on.
//   · The AI iteration limit is no longer edited here: the max repeat count is a personal
//     setting only (⚙ AI tab, /me/ai-preferences, 1~30).
//   · The title AI is no longer edited here: it is a personal setting only (⚙ settings › AI tab,
//     /me/ai-preferences). The server's ai_title_provider stays as stored ('executor') and is not touched.
//   · Flow work folder: flow_work_dir alone, the path of the `work` folder itself (test/flow,
//     test/line/NN, test/run/<run> below it are made without a setting). A blank stored value means the default
//     FLOW_WORK_DIR_DEFAULT, which GET answers and the line shows. A cleared field (or ↺) sends a blank value
//     (the stored one is cleared) and the line shows the default again; a blank field over an already default value
//     is not a change. No restart needed. The field is as wide as the storage folder line and shows a long value whole
//     on hover.
// The screen carries no explanatory text, range or default; the Restart required tags and the one-line
// environment variable notice stay.
// A save is complete only when the PATCH answer carries the value(s) (Scratch: exactly the sent pair; the
// upload limit: the server's corrected value, which then fills the field even when it is the value stored before)
// AND a re-read GET agrees; otherwise the line shows an error, keeps the input (the re-read value is only the
// stored value the line compares with, so the same input can be sent again) and the Autosave indicator reads
// Not saved.
// There is no unsaved-changes question on this screen any more: nothing is left unsaved once a field is left.
// the Storage location card also carries the start-time storage folder (one place now, it used to be on
// Server startup settings too), saved to the system environment and tagged Restart required
// (StartupSettingRows; drawn only for someone who may change System settings).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AttachmentRequestSettingsCard from '../components/AttachmentRequestSettingsCard.vue'
import AutoSettingRow, { type SettingUnit } from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import StartupLoadState from '../components/StartupLoadState.vue'
import StartupSettingRows from '../components/StartupSettingRows.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import { getSystemSettings, getSystemStorageRoot, saveAttachUploadMaxMb, saveFlowWorkDir, saveScratchRetention, saveTestImageFormat } from '../api'
import type { ScratchUnit, SystemSettingRow, SystemStorageRoot, TestImageFormat } from '../types'

const SCRATCH_UNITS: readonly ScratchUnit[] = ['minute', 'hour', 'day']
const MINUTES_PER_UNIT: Record<ScratchUnit, number> = { minute: 1, hour: 60, day: 1440 }
// The server turns the pair into a Python timedelta(minutes=…); beyond 999999999 days it overflows
// and answers 422 "too large". The same bound here keeps such a pair from being sent at all.
const MAX_SCRATCH_MINUTES = 999999999n * 1440n + 1439n
/** The server's default pair (scratch_retention.DEFAULT_VALUE / DEFAULT_UNIT): 1 day. */
const SCRATCH_DEFAULT_MINUTES = 1 * 1440
const SCRATCH_LINE = 'scratch_ttl'
const ATTACH_UPLOAD_MIN_MB = 1
const ATTACH_UPLOAD_MAX_MB = 100
/** The server's DEFAULT_MB (attachments/upload_limit.py). */
const ATTACH_UPLOAD_DEFAULT_MB = 20
const ATTACH_UPLOAD_KEY = 'attach_upload_max_mb'
const TEST_IMAGE_KEY = 'test_image_format'
/** The server's FORMATS and DEFAULT_FORMAT (settings/system/evidence_image_format.py), in the order shown. */
const TEST_IMAGE_FORMATS: readonly TestImageFormat[] = ['png256_webp', 'webp', 'png256', 'original']
const TEST_IMAGE_DEFAULT: TestImageFormat = 'png256_webp'
const FLOW_WORK_DIR_KEY = 'flow_work_dir'
/** The server's DEFAULT_FLOW_WORK_DIR (infra/storage/paths.py): what a blank or missing stored value means. */
const FLOW_WORK_DIR_DEFAULT = '${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work'
/** The start-time folder shown in the Storage location card, tagged Restart required. */
const FOLDERS = ['storage_dir'] as const

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

// ── Save Root ──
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

/** Load the lines from one GET; a missing scratch row is a failed load, not a default. */
async function loadSettings() {
  settingsLoading.value = true
  settingsError.value = ''
  try {
    const rows = await getSystemSettings()
    const scratch = scratchIn(rows)
    if (!scratch) throw new Error(t('gui.settings.general.errors.bad_response'))
    scratchStored.value = scratch
    // Its own line: a server without this row only disables this card, not the others.
    attachStored.value = attachIn(rows)
    testImageStored.value = testImageIn(rows)
    // Its own line too: a server without the row only disables this card.
    workStored.value = workIn(rows)
  } catch (err) {
    settingsError.value = err instanceof Error ? err.message : String(err)
  } finally {
    settingsLoading.value = false
  }
}

// ── one save per line, reported on that line and by the Autosave indicator ──
const saving = ref<Record<string, boolean>>({})
const lineError = ref<Record<string, string>>({})
/** Per line: the field keeps what was typed while the save is out and after it could not be confirmed. The stored
 *  value a re-read brings is still taken as the line's value (what ↺ and "no change" compare with), so typing the
 *  same input again sends it again. A confirmed save shows the stored value in the field. */
const holding = ref<Record<string, boolean>>({})

const failed = (key: string) => new Error(t(`gui.settings.general.errors.${key}`))

async function saveLine(line: string, task: () => Promise<void>) {
  saving.value = { ...saving.value, [line]: true }
  lineError.value = { ...lineError.value, [line]: '' }
  holding.value = { ...holding.value, [line]: true }
  try {
    await auto.save(line, async () => {
      try {
        await task()
      } catch (err) {
        lineError.value = { ...lineError.value, [line]: err instanceof Error ? err.message : String(err) }
        throw err
      }
      holding.value = { ...holding.value, [line]: false }
    })
  } finally {
    saving.value = { ...saving.value, [line]: false }
  }
}

// ── Scratch retention period ──
const scratchStored = ref<Pair | null>(null)

const scratchUnits = computed<SettingUnit[]>(() => SCRATCH_UNITS.map((unit) => (
  { id: unit, factor: MINUTES_PER_UNIT[unit], label: t(`gui.settings.general.scratch.units.${unit}`) })))

/** The server's own rule (scratch_retention.parse): a positive integer, minute/hour/day, no overflow. '' = fine. */
function scratchCheck(value: string, unit: string): string {
  if (!/^[1-9][0-9]*$/.test(value)) return t('gui.settings.general.scratch.invalid_value')
  if (!(SCRATCH_UNITS as readonly string[]).includes(unit)) return t('gui.settings.general.scratch.invalid_unit')
  if (BigInt(value) * BigInt(MINUTES_PER_UNIT[unit as ScratchUnit]) > MAX_SCRATCH_MINUTES) {
    return t('gui.settings.general.scratch.too_large')
  }
  return ''
}

/** Why the stored pair is not one the server accepts ('' when it is). */
const scratchStoredProblem = computed(() => {
  const pair = scratchStored.value
  return pair ? scratchCheck(pair.value.trim(), pair.unit) : ''
})

/** The line's value: the stored pair in minutes, or the stored text as it is when the pair is not a valid one. */
const scratchModel = computed<number | string>(() => {
  const pair = scratchStored.value
  if (!pair) return ''
  if (scratchStoredProblem.value) return pair.value
  return Number(pair.value) * MINUTES_PER_UNIT[pair.unit as ScratchUnit]
})

/** The pair committed last and not sent yet. */
let scratchNext: { value: string; unit: ScratchUnit } | null = null

/** The line commits minutes and the unit chosen; the pair sent is the typed value in that unit, unchanged.
 *  Leaving the amount and choosing a unit right after it commit twice: the second pair waits for the first save, so
 *  the pair committed last is the one stored. Only the last pair's result is reported. */
async function saveScratch(minutes: number, chosen: string) {
  if (!(SCRATCH_UNITS as readonly string[]).includes(chosen)) return // the line refuses such a unit before committing
  const unit = chosen as ScratchUnit
  scratchNext = { value: String(minutes / MINUTES_PER_UNIT[unit]), unit }
  if (saving.value[SCRATCH_LINE]) return // the save that is out sends it next
  await saveLine(SCRATCH_LINE, async () => {
    while (scratchNext) {
      const pair = scratchNext
      scratchNext = null
      try {
        await sendScratch(pair.value, pair.unit)
      } catch (err) {
        if (!scratchNext) throw err
      }
    }
  })
}

async function sendScratch(value: string, unit: ScratchUnit) {
  const answered = scratchIn(await saveScratchRetention(value, unit))
  if (!answered || answered.value !== value || answered.unit !== unit) {
    await rereadScratch()
    throw failed('unconfirmed')
  }
  const reread = await rereadScratch()
  if (!reread || reread.value !== value || reread.unit !== unit) throw failed('reread_mismatch')
}

/** Re-read after a save; the stored pair becomes the line's value (shown only once the save is confirmed). */
async function rereadScratch(): Promise<Pair | null> {
  try {
    const pair = scratchIn(await getSystemSettings())
    if (pair) scratchStored.value = pair
    return pair
  } catch {
    return null
  }
}

// ── Attachment upload limit (MB per file) ──
const attachStored = ref<number | null>(null)

function attachIn(rows: SystemSettingRow[] | undefined): number | null {
  const value = rowValue(rows, ATTACH_UPLOAD_KEY)
  return value === null || !/^[0-9]+$/.test(value.trim()) ? null : Number(value)
}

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

async function saveAttach(mb: number) {
  await saveLine(ATTACH_UPLOAD_KEY, async () => {
    // The server corrects by the same rule and answers the stored value: the line shows that value.
    const answered = attachIn(await saveAttachUploadMaxMb(String(mb)))
    if (answered === null) {
      await rereadAttach()
      throw failed('unconfirmed')
    }
    attachStored.value = answered
    const reread = await rereadAttach()
    if (reread !== answered) throw failed('reread_mismatch')
  })
}

async function rereadAttach(): Promise<number | null> {
  try {
    const value = attachIn(await getSystemSettings())
    if (value !== null) attachStored.value = value
    return value
  } catch {
    return null
  }
}

// ── Test images ──
const testImageStored = ref<TestImageFormat | null>(null)
const testImageOptions = computed(() => TEST_IMAGE_FORMATS.map((value) => (
  { value, label: t(`gui.settings.general.test_image.formats.${value}`) })))

function testImageIn(rows: SystemSettingRow[] | undefined): TestImageFormat | null {
  const value = rowValue(rows, TEST_IMAGE_KEY)
  return TEST_IMAGE_FORMATS.find((format) => format === value) ?? null
}

async function saveTestImage(format: TestImageFormat) {
  await saveLine(TEST_IMAGE_KEY, async () => {
    // The list always shows the stored value again, so an unconfirmed save has no input to keep.
    const answered = testImageIn(await saveTestImageFormat(format))
    if (await rereadTestImage() !== format || answered !== format) throw new Error(t('gui.settings.errors.save_failed'))
  })
}

async function rereadTestImage(): Promise<TestImageFormat | null> {
  try {
    const value = testImageIn(await getSystemSettings())
    if (value !== null) testImageStored.value = value
    return value
  } catch {
    return null
  }
}

// ── Flow work folder ──
const workStored = ref<string | null>(null)

/** A blank value means the default: the effective folder. */
const effectiveWork = (value: string) => value.trim() || FLOW_WORK_DIR_DEFAULT
/** A cleared field stands for the default and shows it. */
const fixWork = (text: string) => effectiveWork(text)

/** The flow_work_dir row as the effective folder; null when the server has no such row. */
function workIn(rows: SystemSettingRow[] | undefined): string | null {
  const value = rowValue(rows, FLOW_WORK_DIR_KEY)
  return value === null ? null : effectiveWork(value)
}

async function saveWork(folder: string) {
  // The default is saved as a blank value: the stored one is cleared.
  const value = folder === FLOW_WORK_DIR_DEFAULT ? '' : folder
  const expected = effectiveWork(value)
  await saveLine(FLOW_WORK_DIR_KEY, async () => {
    if (rowValue(await saveFlowWorkDir(value), FLOW_WORK_DIR_KEY) === null) {
      await rereadWork()
      throw failed('unconfirmed')
    }
    const reread = await rereadWork()
    if (reread !== expected) throw failed('reread_mismatch')
  })
}

async function rereadWork(): Promise<string | null> {
  try {
    const value = workIn(await getSystemSettings())
    if (value !== null) workStored.value = value
    return value
  } catch {
    return null
  }
}

onMounted(() => {
  void loadRoot()
  void loadSettings()
})
</script>

<style scoped>
/* Every line keeps the same control column, as wide as the folder lines (wide), so the inputs line up. */
.general-body { --asr-ctl: 360px; --asr-select: 200px; }
</style>
