<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="work" />
    </template>

    <section class="fgs-panel" data-panel="system-work">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="timer" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.work') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_work') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body work-body">
        <LoadingState v-if="loading" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="loadError" :title="t('gui.settings.errors.load_failed')" :message="loadError">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else>
          <div v-for="section in SECTIONS" :key="section.id" class="fgs-sec" :data-card="section.id">
            <div class="fgs-sec-head"><h3>{{ t(`gui.settings.run.sections.${section.id}`) }}</h3></div>
            <div class="fgs-rows">
              <AutoSettingRow
                v-for="row in present(section.rows)"
                :key="row.key"
                v-bind="rowProps(row)"
                @commit="(value) => commit(row.key, value)"
              />
            </div>
          </div>
          <details class="work-adv" data-card="advanced">
            <summary>{{ t('gui.settings.run.sections.advanced') }}</summary>
            <div class="fgs-rows">
              <AutoSettingRow
                v-for="row in present(ADVANCED)"
                :key="row.key"
                v-bind="rowProps(row)"
                @commit="(value) => commit(row.key, value)"
              />
            </div>
          </details>
        </template>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › AI · Command execution › AI work. The numbers an operator used to
// set through FLOWGATE_* environment variables: job workers and retries, the size of a document an AI may
// submit, the source check limits. GET/PATCH /system/runtime-settings; a saved value applies at once (no
// restart) and there is no save button -- see AutoSettingRow. The Self-check lines and the Blocked commands
// moved to Command execution (SystemCommandSettingsView).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow, { type SettingUnit } from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import { getRuntimeSettings, saveRuntimeSettings, type RuntimeItem, type RuntimeValue } from '../systemRuntimeApi'

type UnitSet = 'short' | 'long' | 'size'
interface Row { key: string; units?: UnitSet; hint?: boolean }

const SECTIONS: readonly { id: string; rows: readonly Row[] }[] = [
  { id: 'jobs', rows: [
    { key: 'job_workers_per_instance' },
    { key: 'retry_max_attempts' },
    { key: 'retry_max_delay_sec', units: 'short' },
  ] },
  { id: 'inbox', rows: [
    { key: 'inbox_content_max_bytes', units: 'size' },
    { key: 'inbox_dryrun_max' },
    { key: 'policy_reject_limit', hint: true },
  ] },
  { id: 'source', rows: [
    { key: 'source_max_files' },
    { key: 'source_max_total_bytes', units: 'size' },
    { key: 'source_measure_seconds', units: 'short' },
  ] },
]
const ADVANCED: readonly Row[] = [
  { key: 'reconcile_auto_window_sec', units: 'long' },
  { key: 'pin_awaiting_cleanup_alert_sec', units: 'long' },
]

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

const unit = (id: string, factor: number): SettingUnit => ({ id, factor, label: t(`gui.settings.auto.units.${id}`) })
const UNITS = computed<Record<UnitSet, SettingUnit[]>>(() => ({
  short: [unit('sec', 1), unit('min', 60)],
  long: [unit('hour', 3600), unit('day', 86400)],
  size: [unit('mb', 1048576)],
}))

const items = ref<Record<string, RuntimeItem>>({})
const loading = ref(true)
const loadError = ref('')

function take(list: RuntimeItem[]) {
  items.value = Object.fromEntries(list.map((item) => [item.key, item]))
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    take(await getRuntimeSettings())
  } catch (err) {
    loadError.value = auto.message(err)
  } finally {
    loading.value = false
  }
}

/** A server that does not know a key simply has no line for it. */
const present = (rows: readonly Row[]) => rows.filter((row) => items.value[row.key])

function rowProps(row: Row) {
  const item = items.value[row.key]
  return {
    name: row.key,
    kind: 'number' as const,
    label: t(`gui.settings.run.rows.${row.key}`),
    modelValue: item.value,
    defaultValue: item.default,
    min: item.min,
    max: item.max,
    units: row.units ? UNITS.value[row.units] : [],
    hint: row.hint ? t(`gui.settings.run.hints.${row.key}`) : '',
    serverProblem: auto.problems.value[row.key] ?? '',
  }
}

async function commit(key: string, value: RuntimeValue) {
  await auto.save(key, async () => { take(await saveRuntimeSettings({ [key]: value })) })
}

onMounted(() => { void load() })
</script>

<style scoped>
.work-body { --asr-ctl: 188px; }
.work-adv { margin-top: 22px; }
.work-adv > summary { cursor: pointer; font-size: var(--fg2-theme-fs-body, 14.5px); font-weight: 650; color: var(--fg2-theme-text, #ebf3fe); margin-bottom: 10px; }
</style>
