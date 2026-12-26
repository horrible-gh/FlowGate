<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="keys" />
    </template>

    <section class="fgs-panel" data-panel="system-keys">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="key" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.keys') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_keys') }}</p>
        </div>
      </div>

      <div class="fgs-panel-body keys-body">
        <LoadingState v-if="startup.status.value === 'loading' && !view" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="startup.status.value === 'error' || !view" :title="t('gui.settings.startup.load_failed')" :message="startup.error.value ? auto.message(startup.error.value) : ''" data-testid="startup-load-error">
          <template #action>
            <Button variant="secondary" @click="startup.ensure(true)">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <div v-else class="fgs-sec" data-card="keys">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.startup.sections.keys') }}</h3></div>
          <div class="fgs-rows">
            <div v-for="key in view.keys" :key="key.key" class="fgs-row" :data-key="key.key">
              <div class="fgs-row-label">
                <strong>{{ t(`gui.settings.startup.keys.${key.key}`) }}<span class="fgs-badge amber key-tag">{{ t('gui.settings.auto.restart_needed') }}</span></strong>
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
      </div>
    </section>

    <!-- Key replacement: generated, or typed (never shown again) -->
    <ModalShell :open="keyOpen !== ''" size="sm" phone-full :aria-label="keyTitle" @close="closeKey">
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
// System › Server › Security keys. The six secret keys that sat at the bottom of the former Start server
// Settings screen. A key is never displayed: it is generated or typed once, written to the system
// environment and applied by a restart (/system/startup-settings/keys/{key}); the strip above every
// System screen offers the restart (SystemRestartBanner).
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import SettingsIcon from '../SettingsIcon.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import { useSystemStartup } from '../components/systemStartup'
import { useAutoSettings } from '../components/useAutoSettings'

const { t } = useI18n()
const systemNav = useSystemNav()
const auto = useAutoSettings()
const startup = useSystemStartup()
const view = startup.view
void startup.ensure()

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
    await startup.replaceKey(keyOpen.value, keyMode.value === 'typed' ? keyValue.value.trim() : null)
    keyOpen.value = ''
    keyValue.value = ''
  } catch (err) {
    keyError.value = auto.message(err)
  } finally {
    keySaving.value = false
  }
}
</script>

<style scoped>
.fgs-btn.warn { background: var(--fg2-theme-warn-bg, #6b4a12); border-color: var(--fg2-theme-warn-line, #b78528); color: var(--fg2-theme-warn, #fff3d6); }
.fgs-btn.warn:hover:not(:disabled) { background: var(--fg2-theme-warn-bg, #815a17); }
.key-tag { margin-left: 6px; font-weight: 600; }
.key-set { color: var(--fg2-theme-ok, #7ee2b0); }
.key-missing { color: var(--fg2-theme-warn, #f3c66b); }
.key-pending { color: var(--fg2-theme-warn, #f2be55); }
.dlg { display: grid; gap: 12px; padding: 6px 2px 2px; font-size: 13px; }
.dlg-h { font-size: var(--fg2-theme-fs-title, 15px); font-weight: 700; }
.dlg-box { padding: 9px 12px; border-radius: var(--fg2-theme-r, 9px); background: var(--fg2-side, #0b1c2e); border: 1px solid var(--fg2-theme-line-strong, #22364d); color: var(--fg2-theme-text-2, #b7c8dc); font-size: var(--fg2-theme-fs-body, 12.5px); }
.dlg-radio { display: grid; gap: 10px; }
.dlg-radio label { display: flex; align-items: center; gap: 8px; }
.dlg-radio .fgs-input { flex: 1; }

/* FlowGate theme only (theme.css). */
:where(:root[data-flowgate-theme]) .fgs-btn.warn:hover:not(:disabled) { border-color: var(--fg2-theme-warn); }
</style>
