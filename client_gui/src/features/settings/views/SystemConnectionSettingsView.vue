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

        <!-- Another web server serves the help: what to do there, in order. -->
        <div v-if="!loading && !loadError && items.help_location" class="fgs-sec conn-help" data-card="help">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.connection.sections.help') }}</h3></div>
          <div class="fgs-rows">
            <AutoSettingRow
              name="help_location"
              kind="select"
              :label="t('gui.settings.connection.rows.help_location')"
              :options="helpPlaces"
              :model-value="items.help_location.value"
              :default-value="items.help_location.default"
              :server-problem="auto.problems.value.help_location ?? ''"
              @commit="(value) => commit('help_location', value)"
            />
            <template v-if="helpOutside && items.help_url">
              <div class="fgs-row" data-help-step="file">
                <div class="fgs-row-label">
                  <strong><span class="conn-step">1</span>{{ t('gui.settings.connection.help.file') }}</strong>
                  <small v-if="helpFile" data-testid="help-file-name">{{ helpFile }}</small>
                  <small v-if="downloadProblem" class="fgs-error" role="alert" data-testid="help-download-problem">{{ t(`gui.settings.connection.help.${downloadProblem}`) }}<template v-if="downloadReason">: {{ downloadReason }}</template></small>
                </div>
                <div class="fgs-row-ctrl">
                  <Button class="conn-act" size="sm" :loading="downloading" data-testid="help-download" @click="downloadHelp">{{ t('gui.settings.connection.help.download') }}</Button>
                </div>
              </div>
              <div class="fgs-row conn-unzip" data-help-step="unzip">
                <div class="fgs-row-label">
                  <strong><span class="conn-step">2</span>{{ t('gui.settings.connection.help.unzip') }}</strong>
                  <small>{{ t('gui.settings.connection.help.nginx') }}</small>
                </div>
                <div class="fgs-row-ctrl">
                  <pre class="conn-code" data-testid="help-nginx">{{ NGINX }}</pre>
                  <CopyButton class="conn-act" :text="NGINX" :label="t('gui.settings.connection.help.copy')" :done-label="t('gui.settings.connection.help.copied')" :failed-label="t('gui.settings.connection.help.copy_failed')" data-testid="help-copy" />
                </div>
              </div>
              <AutoSettingRow
                name="help_url"
                kind="text"
                wide
                data-help-step="url"
                placeholder="https://example.com/help/"
                :label="t('gui.settings.connection.rows.help_url')"
                :hint="t('gui.settings.connection.hints.help_url')"
                :model-value="items.help_url.value"
                :default-value="items.help_url.default"
                :check="helpUrlProblem"
                :server-problem="auto.problems.value.help_url ?? ''"
                @commit="commitHelpUrl"
              >
                <template #lead><span class="conn-step">3</span></template>
                <template #action>
                  <Button class="conn-act" size="sm" :disabled="!helpUrl || savingHelpUrl" data-testid="help-open" @click="openHelpUrl">{{ t('gui.settings.connection.help.open') }}<LineIcon name="external" class="conn-external" /></Button>
                </template>
              </AutoSettingRow>
            </template>
          </div>
        </div>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › Server › Connection. Where the server listens — port, bind address, server ID, read when it
// starts, so tagged Restart required (StartupSettingRows, /system/startup-settings) — and the address an AI
// is told to reach FlowGate at, which applies at once (/system/runtime-settings). The diagnostic logs that
// shared the former Connection · Log screen moved to Log · Diagnostics (SystemLogsSettingsView).
// Last, where the help site is served: by this server, or by another web server the administrator puts the built files on.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import CopyButton from '@/components/ui/CopyButton.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LineIcon from '@/components/ui/LineIcon.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { helpPageUrl } from '@/core/help/helpSite'
import { readServerVersion } from '@/core/help/serverVersion'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import StartupLoadState from '../components/StartupLoadState.vue'
import StartupSettingRows from '../components/StartupSettingRows.vue'
import { useSystemNav } from '../components/systemNav'
import { useSystemStartup } from '../components/systemStartup'
import { useAutoSettings } from '../components/useAutoSettings'
import { downloadHelpFile, getRuntimeSettings, saveRuntimeSettings, type RuntimeItem, type RuntimeValue } from '../systemRuntimeApi'

const SERVER = ['port', 'bind_host', 'node_id'] as const
const ADDRESSES = ['agent_api_base'] as const
const ORIGIN = /^https?:\/\/(\[[0-9A-Fa-f:.]+\]|[^/\s:@?#[\]]+)(:\d{1,5})?\/?$/

const NGINX = `location /help/ {
    alias /var/www/flowgate-help/;
    index index.html;
}`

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

// ── help ──
const helpPlaces = computed(() => [
  { value: 'internal', label: t('gui.settings.connection.help.internal') },
  { value: 'external', label: t('gui.settings.connection.help.external') },
])
const helpOutside = computed(() => items.value.help_location?.value === 'external')
const helpUrl = computed(() => String(items.value.help_url?.value ?? ''))
const savingHelpUrl = ref(false)
const helpFile = ref('')
const downloading = ref(false)
const downloadProblem = ref<'' | 'building' | 'not_built' | 'download_failed'>('')
const downloadReason = ref('')

/** Unlike the AI address, a sub path is fine here (https://example.com/help/). */
function isWebAddress(text: string): boolean {
  try {
    return /^https?:\/\//i.test(text) && new URL(text).hostname !== ''
  } catch {
    return false
  }
}
const helpUrlProblem = (text: string) => (text === '' || isWebAddress(text) ? '' : t('gui.settings.auto.reasons.not_http_url'))

async function commitHelpUrl(value: RuntimeValue) {
  savingHelpUrl.value = true
  await commit('help_url', value)
  savingHelpUrl.value = false
}

/** The same first page the Help menu opens there. */
function openHelpUrl() {
  window.open(helpPageUrl(helpUrl.value, 'home'), '_blank', 'noopener,noreferrer')
}

// The file is named after the version it was built with. Without that answer the line shows no name.
watch(helpOutside, async (outside) => {
  if (!outside || helpFile.value) return
  try {
    helpFile.value = `flowgate-help-v${(await readServerVersion()).app_version}.zip`
  } catch {
    helpFile.value = ''
  }
})

async function downloadHelp() {
  downloading.value = true
  downloadProblem.value = ''
  downloadReason.value = ''
  const { result, reason } = await downloadHelpFile(helpFile.value || 'flowgate-help.zip')
  if (result !== 'saved') downloadProblem.value = result === 'failed' ? 'download_failed' : result
  downloadReason.value = reason
  downloading.value = false
}

onMounted(() => { void load() })
</script>

<style scoped>
.conn-body { --asr-ctl: 360px; }

.conn-help { --asr-select: 220px; }
/* The lines here hold a button beside the value, so the value gives way before the line runs past the card. */
.conn-help :deep(.fgs-row-label) { min-width: 130px; }
.conn-help :deep(.fgs-row-ctrl) { flex: 0 1 auto; flex-wrap: nowrap; min-width: 0; max-width: none; }
.conn-help :deep([data-setting='help_location'] .asr-group) { width: auto; }
.conn-help :deep([data-setting='help_url'] .asr-group) { flex: 0 1 var(--asr-ctl); min-width: 0; }
.conn-help :deep([data-setting='help_url'] .fgs-input) { width: 100%; min-width: 0; }
.conn-help :deep([data-help-step] small) { margin-left: 29px; }

.conn-step {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--fg2-accent, #4ba3ff);
  color: var(--fg2-on-blue, #06121f);
  font-size: 12px;
  font-weight: 800;
}

.conn-unzip { align-items: flex-start; }
.conn-unzip .fgs-row-ctrl { align-items: flex-start; }

.conn-code {
  flex: 0 1 360px;
  box-sizing: border-box;
  min-width: 0;
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--fg2-field-line, #31516f);
  border-radius: 8px;
  color: var(--fg2-theme-text-2, #b3cbdf);
  font: 12px/1.65 ui-monospace, Consolas, monospace;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.conn-act { flex: none; min-width: 84px; }
.conn-external { width: 13px; height: 13px; }

@media (max-width: 780px) {
  .conn-code { flex: 1 1 auto; }
  .conn-help :deep([data-setting='help_url'] .asr-group) { flex: 1 1 auto; }
}
</style>
