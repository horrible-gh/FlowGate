<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="connection" />
    </template>

    <section class="fgs-panel" data-panel="system-connection">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="globe" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.connection') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_connection') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body conn-body">
        <!-- The two reads are reported apart: a failed /system/runtime-settings read hides only the addresses, and a
             failed /system/startup-settings read shows its own error and retry (StartupLoadState). -->
        <div v-if="showServer" class="fgs-sec" data-card="server">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.startup.sections.server') }}</h3></div>
          <StartupLoadState :keys="SERVER" :auto="auto" />
          <div v-if="hasServerLines" class="fgs-rows">
            <StartupSettingRows :keys="SERVER" :auto="auto" />
          </div>
        </div>

        <div class="fgs-sec" data-card="address">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.connection.sections.address') }}</h3></div>
          <LoadingState v-if="loading" inline size="sm" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="loadError" compact :title="t('gui.settings.errors.load_failed')" :message="loadError" data-testid="runtime-load-error">
            <template #action>
              <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <div v-else class="fgs-rows">
            <AutoSettingRow
              v-for="key in ADDRESSES.filter((k) => items[k])"
              :key="key"
              :name="key"
              kind="text"
              wide
              :label="t(`gui.settings.connection.rows.${key}`)"
              :hint="t(`gui.settings.connection.hints.${key}`)"
              :model-value="items[key].value"
              :default-value="items[key].default"
              :check="originProblem"
              :server-problem="auto.problems.value[key] ?? ''"
              @commit="(value) => commit(key, value)"
            />
          </div>
        </div>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › Server › Connection (F127-2). Where the server listens — port, bind address, server ID, read when it
// starts, so tagged Restart required (StartupSettingRows, /system/startup-settings) — and the two addresses an AI
// is told to reach FlowGate at, which apply at once (/system/runtime-settings). The diagnostic logs that
// shared the former Connection · Log screen moved to Log · Diagnostics (SystemLogsSettingsView).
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
import { useSystemStartup } from '../components/systemStartup'
import { useAutoSettings } from '../components/useAutoSettings'
import { getRuntimeSettings, saveRuntimeSettings, type RuntimeItem, type RuntimeValue } from '../systemRuntimeApi'

const SERVER = ['port', 'bind_host', 'node_id'] as const
const ADDRESSES = ['agent_api_base', 'operator_api_base'] as const
const ORIGIN = /^https?:\/\/(\[[0-9A-Fa-f:.]+\]|[^/\s:@?#[\]]+)(:\d{1,5})?\/?$/

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()
const startup = useSystemStartup()

const items = ref<Record<string, RuntimeItem>>({})
const loading = ref(true)
const loadError = ref('')

const hasServerLines = computed(() => SERVER.some((key) => startup.item(key)))
/** The Server card stays while its lines are being read or their read failed (to show that, with a retry). */
const showServer = computed(() => hasServerLines.value || startup.status.value === 'loading' || startup.status.value === 'error')
const originProblem = (text: string) => (text === '' || ORIGIN.test(text) ? '' : t('gui.settings.auto.reasons.not_origin'))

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
.conn-body { --asr-ctl: 360px; }
</style>
