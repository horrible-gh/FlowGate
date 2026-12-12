import { computed, ref } from 'vue'
import { isSettingsRequirementMet, type SettingsRequirement } from '../access'
import { SettingSaveError, getStartupSettings, replaceStartupKey, saveStartupSettings, type StartupItem, type StartupView } from '../systemRuntimeApi'

// F127-2: the values the server reads when it starts (/system/startup-settings) no longer have a
// screen of their own. Each one sits on the screen it is about (Connection, General, Security keys, Log · Diagnostics,
// Voice input, Environment variables · PATH) with a `Restart required` tag, and the "N waiting for restart · Restart server" strip
// sits above every System screen (SystemRestartBanner). They all read and save through this one
// shared view, so a save on one screen updates the strip and the menu counts at once.

/** The System screen each start-time value is shown on (menu key in ../settingsMenu). */
export const STARTUP_SCREEN: Readonly<Record<string, string>> = {
  port: 'connection',
  bind_host: 'connection',
  node_id: 'connection',
  storage_dir: 'general',
  design_reopen_dir: 'general',
  voice_dir: 'voice',
  db_log: 'logs',
  dependency_pin_policy: 'logs',
  cli_env_passthrough: 'env',
}
/** The secret keys all live on Security keys. */
export const KEYS_SCREEN = 'keys'

const MANAGE: SettingsRequirement = { system: ['system.settings.manage'] }

const view = ref<StartupView | null>(null)
/** `error`: the last read failed (`error` holds why); a view read before stays shown. `unsupported`: the server
 *  has no /system/startup-settings (an older one, 404), so there is nothing to show and nothing to retry. */
const status = ref<'idle' | 'loading' | 'ready' | 'error' | 'unsupported'>('idle')
const error = ref<unknown>(null)
let inflight: Promise<void> | null = null

async function load(): Promise<void> {
  if (inflight) return inflight
  status.value = 'loading'
  error.value = null
  inflight = (async () => {
    try {
      view.value = await getStartupSettings()
      status.value = 'ready'
    } catch (err) {
      // A failed read no longer hides what was read before (the lines, the strip and the counts stay);
      // every screen that shows start-time lines reports it with a retry (StartupLoadState).
      if (err instanceof SettingSaveError && err.status === 404) {
        status.value = 'unsupported'
      } else {
        error.value = err
        status.value = 'error'
      }
    } finally {
      inflight = null
    }
  })()
  return inflight
}

/** Loads once per session (a failed read is tried again by the next screen that asks); `force` reads again
 *  (after a restart, or the retry button of StartupLoadState). Only for
 *  someone who may change System settings (the same right the start-time values have always needed). */
function ensure(force = false): Promise<void> {
  if (!isSettingsRequirementMet(MANAGE)) return Promise.resolve()
  if (status.value === 'loading') return inflight ?? Promise.resolve()
  if (!force && (status.value === 'ready' || status.value === 'unsupported')) return Promise.resolve()
  return load()
}

async function save(key: string, value: string | boolean): Promise<void> {
  view.value = await saveStartupSettings({ [key]: value })
  status.value = 'ready'
  error.value = null
}

async function replaceKey(key: string, value: string | null): Promise<void> {
  view.value = await replaceStartupKey(key, value)
  status.value = 'ready'
  error.value = null
}

const item = (key: string): StartupItem | null => view.value?.items.find((entry) => entry.key === key) ?? null

/** Pending (saved, not yet applied) start-time values per System screen. */
const pendingByScreen = computed<Record<string, number>>(() => {
  const counts: Record<string, number> = {}
  for (const entry of view.value?.items ?? []) {
    const screen = STARTUP_SCREEN[entry.key]
    if (entry.pending && screen) counts[screen] = (counts[screen] ?? 0) + 1
  }
  const keys = (view.value?.keys ?? []).filter((key) => key.pending).length
  if (keys) counts[KEYS_SCREEN] = (counts[KEYS_SCREEN] ?? 0) + keys
  return counts
})

export function useSystemStartup() {
  return { view, status, error, ensure, save, replaceKey, item, pendingByScreen }
}

/** Tests only: forget the shared view. */
export function resetSystemStartup() {
  view.value = null
  status.value = 'idle'
  error.value = null
  inflight = null
}
