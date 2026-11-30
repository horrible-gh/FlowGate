<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="startup" />
    </template>

    <section class="fgs-panel" data-panel="system-startup">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="server" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.startup') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_startup') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body startup-body">
        <LoadingState v-if="loading" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="loadError" :title="t('gui.settings.errors.load_failed')" :message="loadError">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else-if="view">
          <div v-if="view.pending_count > 0" class="startup-banner" :class="view.restart_supported ? 'amber' : 'blue'" data-testid="restart-banner">
            <div class="grow">
              <b>{{ t('gui.settings.startup.pending', { count: view.pending_count }) }}</b>
              <template v-if="!view.restart_supported"> · {{ t('gui.settings.startup.manual') }}</template>
            </div>
            <button v-if="view.restart_supported" type="button" class="fgs-btn warn" data-testid="restart-open" @click="restartOpen = true">
              {{ t('gui.settings.startup.restart_server') }}
            </button>
          </div>

          <div v-for="section in sections" :key="section.id" class="fgs-sec" :data-card="section.id">
            <div class="fgs-sec-head"><h3>{{ t(`gui.settings.startup.sections.${section.id}`) }}</h3></div>
            <div class="fgs-rows">
              <AutoSettingRow
                v-for="item in section.items"
                :key="item.key"
                :name="item.key"
                :kind="item.kind === 'policy' ? 'select' : 'text'"
                :wide="WIDE.has(item.key)"
                :label="t(`gui.settings.startup.rows.${item.key}`)"
                :hint="hintOf(item.key)"
                :note="item.pending ? t('gui.settings.auto.after_restart', { value: shown(item) }) : ''"
                :model-value="item.value"
                :default-value="item.default ?? undefined"
                :options="item.kind === 'policy' ? policies : []"
                :check="checks[item.key]"
                :server-problem="auto.problems.value[item.key] ?? ''"
                @commit="(value) => commit(item.key, String(value))"
              />
            </div>
          </div>

          <div class="fgs-sec" data-card="keys">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.startup.sections.keys') }}</h3></div>
            <div class="fgs-rows">
              <div v-for="key in view.keys" :key="key.key" class="fgs-row" :data-key="key.key">
                <div class="fgs-row-label">
                  <strong>{{ t(`gui.settings.startup.keys.${key.key}`) }}</strong>
                  <small>
                    <span :class="key.set ? 'key-set' : 'key-missing'">{{ t(key.set ? 'gui.settings.startup.key_set' : 'gui.settings.startup.key_missing') }}</span>
                    <span v-if="key.pending" class="key-pending"> · {{ t('gui.settings.startup.key_pending') }}</span>
                  </small>
                </div>
                <div class="fgs-row-ctrl">
                  <button type="button" class="fgs-btn" data-testid="key-open" @click="openKey(key.key)">
                    {{ t(key.set ? 'gui.settings.startup.replace' : 'gui.settings.startup.set') }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </section>

    <!-- Restart: what will apply and what is cut off -->
    <ModalShell :open="restartOpen" size="sm" :aria-label="t('gui.settings.startup.restart_title')" @close="closeRestart">
      <div class="dlg" data-testid="restart-dialog">
        <div class="dlg-h">{{ t(restarting ? 'gui.settings.startup.restarting' : 'gui.settings.startup.restart_title') }}</div>
        <template v-if="!restarting">
          <ul class="dlg-list">
            <li v-for="line in pendingLines" :key="line.key">{{ line.label }}<template v-if="line.value !== null"> → <span class="fgs-mono">{{ line.value }}</span></template></li>
          </ul>
          <div v-if="interruptedText" class="dlg-box" data-testid="restart-interrupted">{{ interruptedText }}</div>
          <p v-if="restartError" class="fgs-error" role="alert">{{ restartError }}</p>
        </template>
        <LoadingState v-else inline size="sm" :label="t('gui.settings.startup.restart_wait')" />
      </div>
      <template #footer>
        <div v-if="!restarting" class="fgs-modal-actions">
          <button type="button" class="fgs-btn ghost" @click="closeRestart">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn warn" data-testid="restart-confirm" @click="doRestart">{{ t('gui.settings.startup.restart') }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- Key replacement: generated, or typed (never shown again) -->
    <ModalShell :open="keyOpen !== ''" size="sm" :aria-label="keyTitle" @close="closeKey">
      <div class="dlg" data-testid="key-dialog">
        <div class="dlg-h">{{ keyTitle }}</div>
        <div class="dlg-radio">
          <label><input v-model="keyMode" type="radio" value="auto" /> {{ t('gui.settings.startup.key_auto') }}</label>
          <label>
            <input v-model="keyMode" type="radio" value="typed" /> {{ t('gui.settings.startup.key_typed') }}
            <input
              v-model="keyValue"
              class="fgs-input"
              type="password"
              autocomplete="new-password"
              :disabled="keyMode !== 'typed'"
              data-testid="key-value"
              @focus="keyMode = 'typed'"
            />
          </label>
        </div>
        <div v-if="keyOpen === 'agent_pepper' && view && view.agent_count" class="dlg-box" data-testid="key-agents">
          {{ t('gui.settings.startup.key_agents', { count: view.agent_count }) }}
        </div>
        <p v-if="keyError" class="fgs-error" role="alert" data-testid="key-error">{{ keyError }}</p>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn ghost" :disabled="keySaving" @click="closeKey">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn warn" :disabled="keySaving || (keyMode === 'typed' && !keyValue.trim())" data-testid="key-confirm" @click="saveKey">
            {{ t(keyIsSet ? 'gui.settings.startup.replace' : 'gui.settings.startup.set') }}
          </button>
        </div>
      </template>
    </ModalShell>
  </SettingsShell>
</template>

<script setup lang="ts">
// 시스템 › 서버 시작 설정 (F113). Values the server reads when it starts: port, folders, what an
// AI CLI inherits, the keys. A change is saved to the system environment at once (no save
// button) and applies after a restart; until then the line says what will apply. The restart
// button is offered only where something starts the server again (a service or a container);
// elsewhere the banner asks for a manual restart. Keys are never displayed.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow from '../components/AutoSettingRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import {
  getStartupSettings, replaceStartupKey, restartServer, saveStartupSettings, serverAnswers,
  type StartupItem, type StartupView,
} from '../systemRuntimeApi'

const LAYOUT: readonly { id: string; keys: readonly string[] }[] = [
  { id: 'server', keys: ['port', 'bind_host', 'node_id'] },
  { id: 'folders', keys: ['storage_dir', 'voice_dir', 'design_reopen_dir'] },
  { id: 'cli', keys: ['cli_env_passthrough', 'dependency_pin_policy'] },
]
const WIDE = new Set(['storage_dir', 'voice_dir', 'design_reopen_dir', 'cli_env_passthrough'])
const HINTS = new Set(['node_id', 'storage_dir', 'voice_dir', 'design_reopen_dir', 'cli_env_passthrough'])

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()

const view = ref<StartupView | null>(null)
const loading = ref(true)
const loadError = ref('')

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    view.value = await getStartupSettings()
  } catch (err) {
    loadError.value = auto.message(err)
  } finally {
    loading.value = false
  }
}

const sections = computed(() =>
  LAYOUT.map((section) => ({
    id: section.id,
    items: section.keys.map((key) => view.value?.items.find((item) => item.key === key)).filter((item): item is StartupItem => !!item),
  })).filter((section) => section.items.length > 0))

const policies = computed(() => ['warn', 'fail', 'off'].map((value) => ({ value, label: t(`gui.settings.startup.policies.${value}`) })))
const hintOf = (key: string) => (HINTS.has(key) ? t(`gui.settings.startup.hints.${key}`) : '')

function shown(item: StartupItem): string {
  if (item.kind === 'policy') return t(`gui.settings.startup.policies.${item.value}`)
  if (item.kind === 'bool') return t(item.value === 'true' ? 'gui.settings.auto.on' : 'gui.settings.auto.off')
  return item.value === '' ? t('gui.settings.startup.empty') : item.value
}

// The same rules the server applies, so a broken value is caught before it is sent.
const reason = (code: string) => t(`gui.settings.auto.reasons.${code}`)
const checks: Record<string, (text: string) => string> = {
  port: (text) => (/^[0-9]{1,5}$/.test(text) && Number(text) >= 1 && Number(text) <= 65535 ? '' : reason('port_out_of_range')),
  bind_host: (text) => (/^[A-Za-z0-9:.\-]+$/.test(text) ? '' : reason('host_invalid')),
  node_id: (text) => (/^[A-Za-z0-9._-]{0,64}$/.test(text) ? '' : reason('node_id_invalid')),
  storage_dir: (text) => (text === '' ? reason('dir_required') : ''),
  cli_env_passthrough: (text) =>
    (text.split(',').map((part) => part.trim()).filter(Boolean).every((part) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(part)) ? '' : reason('env_name_invalid')),
}

async function commit(key: string, value: string) {
  await auto.save(key, async () => { view.value = await saveStartupSettings({ [key]: value }) })
}

// ── restart ──
const restartOpen = ref(false)
const restarting = ref(false)
const restartError = ref('')
let poll: ReturnType<typeof setTimeout> | undefined

const pendingLines = computed(() => {
  if (!view.value) return []
  const lines: { key: string; label: string; value: string | null }[] = view.value.items
    .filter((item) => item.pending)
    .map((item) => ({ key: item.key, label: t(`gui.settings.startup.rows.${item.key}`), value: shown(item) }))
  for (const key of view.value.keys.filter((k) => k.pending)) {
    lines.push({ key: key.key, label: t(`gui.settings.startup.keys.${key.key}`), value: null })
  }
  return lines
})

const interruptedText = computed(() => {
  const counts = view.value?.interrupted
  if (!counts || (!counts.ai_runs && !counts.self_checks)) return ''
  return t('gui.settings.startup.interrupted', { ai: counts.ai_runs ?? 0, checks: counts.self_checks ?? 0 })
})

function closeRestart() {
  if (!restarting.value) restartOpen.value = false
}

async function doRestart() {
  restartError.value = ''
  try {
    await restartServer()
  } catch (err) {
    restartError.value = auto.message(err)
    return
  }
  restarting.value = true
  const deadline = Date.now() + 10 * 60 * 1000
  const check = async () => {
    if (await serverAnswers()) {
      restarting.value = false
      restartOpen.value = false
      await load()
      return
    }
    if (Date.now() > deadline) {
      restarting.value = false
      restartError.value = t('gui.settings.startup.restart_timeout')
      return
    }
    poll = setTimeout(check, 2000)
  }
  // The server stops a moment after it answers; the first look waits for that.
  poll = setTimeout(check, 4000)
}

// ── keys ──
const keyOpen = ref('')
const keyMode = ref<'auto' | 'typed'>('auto')
const keyValue = ref('')
const keySaving = ref(false)
const keyError = ref('')

const keyIsSet = computed(() => !!view.value?.keys.find((k) => k.key === keyOpen.value)?.set)
const keyTitle = computed(() =>
  keyOpen.value === ''
    ? ''
    : t(keyIsSet.value ? 'gui.settings.startup.key_replace_title' : 'gui.settings.startup.key_set_title', {
      name: t(`gui.settings.startup.keys.${keyOpen.value}`),
    }))

function openKey(key: string) {
  keyOpen.value = key
  keyMode.value = 'auto'
  keyValue.value = ''
  keyError.value = ''
}

function closeKey() {
  if (keySaving.value) return
  keyOpen.value = ''
  keyValue.value = ''
}

async function saveKey() {
  keySaving.value = true
  keyError.value = ''
  try {
    view.value = await replaceStartupKey(keyOpen.value, keyMode.value === 'typed' ? keyValue.value.trim() : null)
    keyOpen.value = ''
    keyValue.value = ''
  } catch (err) {
    keyError.value = auto.message(err)
  } finally {
    keySaving.value = false
  }
}

onMounted(() => { void load() })
onBeforeUnmount(() => clearTimeout(poll))
</script>

<style scoped>
.startup-body { --asr-ctl: 360px; }
.startup-banner { display: flex; align-items: center; gap: 12px; padding: 11px 15px; border-radius: 12px; margin-bottom: 20px; font-size: 13px; border: 1px solid; }
.startup-banner .grow { flex: 1; min-width: 0; }
.startup-banner.amber { border-color: #68512c; background: #2a2212; color: #ecc77e; }
.startup-banner.blue { border-color: #2b4f7c; background: #10263f; color: #bcd6f5; }
.fgs-btn.warn { background: #6b4a12; border-color: #b78528; color: #fff3d6; }
.fgs-btn.warn:hover:not(:disabled) { background: #815a17; }
.key-set { color: #7ee2b0; }
.key-missing { color: #f3c66b; }
.key-pending { color: #f2be55; }
.dlg { display: grid; gap: 12px; padding: 6px 2px 2px; font-size: 13px; }
.dlg-h { font-size: 15px; font-weight: 700; }
.dlg-list { margin: 0; padding-left: 18px; display: grid; gap: 4px; color: #d5e3f2; }
.dlg-box { padding: 9px 12px; border-radius: 9px; background: #0b1c2e; border: 1px solid #22364d; color: #b7c8dc; font-size: 12.5px; }
.dlg-radio { display: grid; gap: 10px; }
.dlg-radio label { display: flex; align-items: center; gap: 8px; }
.dlg-radio .fgs-input { flex: 1; }
</style>
