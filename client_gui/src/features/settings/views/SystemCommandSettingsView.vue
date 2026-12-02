<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="commands" />
    </template>

    <section class="fgs-panel" data-panel="system-commands">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="server" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.commands') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_commands') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body cmd-body">
        <LoadingState v-if="loading" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="loadError" :title="t('gui.settings.errors.load_failed')" :message="loadError">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else>
          <div v-if="present(WAIT).length" class="fgs-sec" data-card="selfcheck">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.run.sections.selfcheck') }}</h3></div>
            <div class="fgs-rows">
              <AutoSettingRow
                v-for="row in present(WAIT)"
                :key="row.key"
                v-bind="rowProps(row)"
                @commit="(value) => commit(row.key, value)"
              />
            </div>
          </div>
          <div v-if="items[DENY_KEY]" class="fgs-sec" data-card="deny">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.run.rows.selfcheck_unblocked') }}</h3></div>
            <div class="fgs-rows">
              <SelfcheckUnblockRow
                :item="items[DENY_KEY]"
                :label="t('gui.settings.run.rows.selfcheck_unblocked')"
                :hint="t('gui.settings.run.hints.selfcheck_unblocked')"
                :problem="auto.problems.value[DENY_KEY] ?? ''"
                :save="(value) => commit(DENY_KEY, value)"
              />
            </div>
          </div>
        </template>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// 시스템 › AI · 명령 실행 › 명령 실행 (F127-2). The Self-check values that used to sit on AI 실행 —
// concurrency, 예비 CPU (kept out of parallel runs), the longest wait — and the 실행 금지 목록 (F119's
// deny list, unblocked per deployment in a dialog, SelfcheckUnblockRow). Same /system/runtime-settings
// contract as before: a saved value applies at once. The per-command limit table and the RAM budget
// bar are added by F127-4 (명령 실행 화면).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow, { type SettingUnit } from '../components/AutoSettingRow.vue'
import SelfcheckUnblockRow from '../components/SelfcheckUnblockRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import { getRuntimeSettings, saveRuntimeSettings, type RuntimeItem, type RuntimeValue } from '../systemRuntimeApi'

type UnitSet = 'cpu' | 'time'
interface Row { key: string; units?: UnitSet; hint?: boolean }

const WAIT: readonly Row[] = [
  { key: 'selfcheck_host_limit' },
  { key: 'selfcheck_serial_reserve', units: 'cpu', hint: true },
  { key: 'selfcheck_queue_wait_sec', units: 'time' },
]
const DENY_KEY = 'selfcheck_unblocked'

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

const unit = (id: string, factor: number): SettingUnit => ({ id, factor, label: t(`gui.settings.auto.units.${id}`) })
const UNITS = computed<Record<UnitSet, SettingUnit[]>>(() => ({
  cpu: [unit('cpu', 1)],
  time: [unit('sec', 1), unit('min', 60), unit('hour', 3600)],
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
    hint: row.hint ? t(`gui.settings.run.hints.${row.key}`) : '',
    modelValue: item.value,
    defaultValue: item.default,
    min: item.min,
    max: item.max,
    units: row.units ? UNITS.value[row.units] : [],
    serverProblem: auto.problems.value[row.key] ?? '',
  }
}

/** Resolves true when the value was saved. */
function commit(key: string, value: RuntimeValue): Promise<boolean> {
  return auto.save(key, async () => { take(await saveRuntimeSettings({ [key]: value })) })
}

onMounted(() => { void load() })
</script>

<style scoped>
.cmd-body { --asr-ctl: 188px; }
</style>
