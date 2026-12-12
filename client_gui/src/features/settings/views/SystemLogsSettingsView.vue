<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="logs" />
    </template>

    <section class="fgs-panel" data-panel="system-logs">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="log" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.logs') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_logs') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body logs-body">
        <!-- The two reads are reported apart: a failed /system/runtime-settings read hides only the two switches, and
             a failed /system/startup-settings read shows its own error and retry (StartupLoadState). -->
        <div class="fgs-sec" data-card="logs">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.connection.sections.logs') }}</h3></div>
          <LoadingState v-if="loading" inline size="sm" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="loadError" compact :title="t('gui.settings.errors.load_failed')" :message="loadError" data-testid="runtime-load-error">
            <template #action>
              <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <StartupLoadState :keys="STARTUP" :auto="auto" />
          <div class="fgs-rows">
            <template v-if="!loading && !loadError">
              <AutoSettingRow
                v-for="key in SWITCHES.filter((k) => items[k])"
                :key="key"
                :name="key"
                kind="select"
                :label="t(`gui.settings.connection.rows.${key}`)"
                :hint="key === 'request_cache' ? t('gui.settings.connection.hints.request_cache') : ''"
                :model-value="items[key].value"
                :default-value="items[key].default"
                :options="onOff"
                :server-problem="auto.problems.value[key] ?? ''"
                @commit="(value) => commit(key, value)"
              />
            </template>
            <StartupSettingRows :keys="STARTUP" :auto="auto" />
          </div>
        </div>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › Server › Log · Diagnostics (F127-2). The per-request query log and the request cache apply at once
// (/system/runtime-settings). The SQL log (one line now — it used to show on two screens) and the DB
// driver version check are read when the server starts (/system/startup-settings), so they are tagged
// Restart required (StartupSettingRows).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import StartupLoadState from '../components/StartupLoadState.vue'
import StartupSettingRows from '../components/StartupSettingRows.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import { getRuntimeSettings, saveRuntimeSettings, type RuntimeItem, type RuntimeValue } from '../systemRuntimeApi'

const SWITCHES = ['query_log', 'request_cache'] as const
const STARTUP = ['db_log', 'dependency_pin_policy'] as const

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

const items = ref<Record<string, RuntimeItem>>({})
const loading = ref(true)
const loadError = ref('')

const onOffLabel = (on: boolean) => t(on ? 'gui.settings.auto.on' : 'gui.settings.auto.off')
const onOff = computed(() => [{ value: true, label: onOffLabel(true) }, { value: false, label: onOffLabel(false) }])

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

async function commit(key: string, value: RuntimeValue) {
  await auto.save(key, async () => { take(await saveRuntimeSettings({ [key]: value })) })
}

onMounted(() => { void load() })
</script>

<style scoped>
.logs-body { --asr-ctl: 188px; }
</style>
