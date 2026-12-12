<template>
  <AutoSettingRow
    v-for="entry in present"
    :key="entry.key"
    :name="entry.key"
    :kind="kindOf(entry)"
    :wide="WIDE.has(entry.key)"
    :label="t(`gui.settings.startup.rows.${entry.key}`)"
    :hint="hintOf(entry.key)"
    :tag="t('gui.settings.auto.restart_needed')"
    :note="entry.pending ? t('gui.settings.auto.after_restart', { value: shown(entry) }) : ''"
    :model-value="valueOf(entry)"
    :default-value="defaultOf(entry)"
    :options="optionsOf(entry)"
    :check="checks[entry.key]"
    :server-problem="auto.problems.value[entry.key] ?? ''"
    @commit="(value) => commit(entry.key, entry.kind === 'bool' ? value === true : String(value))"
  />
</template>

<script setup lang="ts">
// F127-2: the start-time values (/system/startup-settings) drawn as lines of the screen they are about,
// each tagged `Restart required`. A save goes to the system environment at once and shows "Applies after restart"
// until the server restarts (the strip above every System screen offers that, SystemRestartBanner).
// A line the server does not send is not drawn; nothing is drawn for a person who cannot read them.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import AutoSettingRow from './AutoSettingRow.vue'
import type { useAutoSettings } from './useAutoSettings'
import { useSystemStartup } from './systemStartup'
import type { StartupItem } from '../systemRuntimeApi'

const props = defineProps<{
  keys: readonly string[]
  /** The screen's auto-save indicator, so these lines report through it too. */
  auto: ReturnType<typeof useAutoSettings>
}>()

const WIDE = new Set(['storage_dir', 'voice_dir', 'design_reopen_dir', 'cli_env_passthrough'])
// The two folders of System › General carry no hint there (F162-4: that screen shows no explanatory text).
const HINTS = new Set(['node_id', 'voice_dir', 'cli_env_passthrough'])

const { t } = useI18n()
const startup = useSystemStartup()
void startup.ensure()

const present = computed(() => props.keys.map((key) => startup.item(key)).filter((entry): entry is StartupItem => !!entry))

const onOff = computed(() => [true, false].map((value) => ({ value, label: t(value ? 'gui.settings.auto.on' : 'gui.settings.auto.off') })))
const policies = computed(() => ['warn', 'fail', 'off'].map((value) => ({ value, label: t(`gui.settings.startup.policies.${value}`) })))

const kindOf = (entry: StartupItem): 'select' | 'text' => (entry.kind === 'policy' || entry.kind === 'bool' ? 'select' : 'text')
const optionsOf = (entry: StartupItem) => (entry.kind === 'policy' ? policies.value : entry.kind === 'bool' ? onOff.value : [])
const valueOf = (entry: StartupItem) => (entry.kind === 'bool' ? entry.value === 'true' : entry.value)
const defaultOf = (entry: StartupItem) => (entry.default === null ? undefined : entry.kind === 'bool' ? entry.default === 'true' : entry.default)
const hintOf = (key: string) => (HINTS.has(key) ? t(`gui.settings.startup.hints.${key}`) : '')

function shown(entry: StartupItem): string {
  if (entry.kind === 'policy') return t(`gui.settings.startup.policies.${entry.value}`)
  if (entry.kind === 'bool') return t(entry.value === 'true' ? 'gui.settings.auto.on' : 'gui.settings.auto.off')
  return entry.value === '' ? t('gui.settings.startup.empty') : entry.value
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

async function commit(key: string, value: string | boolean) {
  await props.auto.save(key, () => startup.save(key, value))
}
</script>
