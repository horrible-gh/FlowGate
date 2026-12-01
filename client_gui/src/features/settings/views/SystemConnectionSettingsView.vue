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
        <LoadingState v-if="loading" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="loadError" :title="t('gui.settings.errors.load_failed')" :message="loadError">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else>
          <div class="fgs-sec" data-card="address">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.connection.sections.address') }}</h3></div>
            <div class="fgs-rows">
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

          <div class="fgs-sec" data-card="logs">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.connection.sections.logs') }}</h3></div>
            <div class="fgs-rows">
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
              <AutoSettingRow
                v-if="dbLog"
                name="db_log"
                kind="select"
                :label="t('gui.settings.connection.rows.db_log')"
                :tag="t('gui.settings.auto.restart_needed')"
                :note="dbLog.pending ? t('gui.settings.auto.after_restart', { value: onOffLabel(dbLog.value === 'true') }) : ''"
                :model-value="dbLog.value === 'true'"
                :default-value="dbLog.default === 'true'"
                :options="onOff"
                :server-problem="auto.problems.value.db_log ?? ''"
                @commit="(value) => commitDbLog(value === true)"
              >
                <template #note-action>
                  · <RouterLink class="conn-link" :to="{ name: 'settings-system-startup' }">{{ t('gui.settings.startup.restart') }}</RouterLink>
                </template>
              </AutoSettingRow>
            </div>
          </div>
        </template>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// 시스템 › 연결 · 로그 (F113). The two addresses an AI is told to reach FlowGate at, and the
// diagnostic logs. Addresses, the per-request query log and the request cache apply at once
// (/system/runtime-settings); the SQL log is read when the database connection is made, so it
// is saved for the next start (/system/startup-settings) and says so.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import {
  getRuntimeSettings, getStartupSettings, saveRuntimeSettings, saveStartupSettings,
  type RuntimeItem, type RuntimeValue, type StartupItem,
} from '../systemRuntimeApi'

const ADDRESSES = ['agent_api_base', 'operator_api_base'] as const
const SWITCHES = ['query_log', 'request_cache'] as const
const ORIGIN = /^https?:\/\/(\[[0-9A-Fa-f:.]+\]|[^/\s:@?#[\]]+)(:\d{1,5})?\/?$/

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

const items = ref<Record<string, RuntimeItem>>({})
const dbLog = ref<StartupItem | null>(null)
const loading = ref(true)
const loadError = ref('')

const onOffLabel = (on: boolean) => t(on ? 'gui.settings.auto.on' : 'gui.settings.auto.off')
const onOff = computed(() => [{ value: true, label: onOffLabel(true) }, { value: false, label: onOffLabel(false) }])

const originProblem = (text: string) => (text === '' || ORIGIN.test(text) ? '' : t('gui.settings.auto.reasons.not_origin'))

function take(list: RuntimeItem[]) {
  items.value = Object.fromEntries(list.map((item) => [item.key, item]))
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [runtime, startup] = await Promise.all([getRuntimeSettings(), getStartupSettings()])
    take(runtime)
    dbLog.value = startup.items.find((item) => item.key === 'db_log') ?? null
  } catch (err) {
    loadError.value = auto.message(err)
  } finally {
    loading.value = false
  }
}

async function commit(key: string, value: RuntimeValue) {
  await auto.save(key, async () => { take(await saveRuntimeSettings({ [key]: value })) })
}

async function commitDbLog(on: boolean) {
  await auto.save('db_log', async () => {
    const view = await saveStartupSettings({ db_log: on })
    dbLog.value = view.items.find((item) => item.key === 'db_log') ?? null
  })
}

onMounted(() => { void load() })
</script>

<style scoped>
.conn-body { --asr-ctl: 360px; }
.conn-link { color: #ffd58a; }
</style>
