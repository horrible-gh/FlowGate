<template>
  <LoadingState v-if="startup.status.value === 'loading' && !present" inline size="sm" :label="t('gui.common.loading')" data-testid="startup-loading" />
  <ErrorState
    v-else-if="startup.status.value === 'error'"
    compact
    :title="t('gui.settings.startup.load_failed')"
    :message="auto.message(startup.error.value)"
    data-testid="startup-load-error"
  >
    <template #action>
      <Button variant="secondary" data-testid="startup-retry" @click="retry">{{ t('gui.common.retry') }}</Button>
    </template>
  </ErrorState>
</template>

<script setup lang="ts">
// F127-2: the read of the start-time values (/system/startup-settings) on the screen that shows some of
// them. It is reported on its own, apart from the screen's other API (/system/runtime-settings and the
// like): a failure of that read does not hide these lines, and a failure of this one shows here with a
// retry (as the former Server startup settings screen did) instead of the lines silently missing. Nothing is drawn
// once the values are read, or for a person who may not read them.
import { computed, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import type { useAutoSettings } from './useAutoSettings'
import { useSystemStartup } from './systemStartup'

const props = defineProps<{
  /** The start-time lines of this screen: while one of them is already shown a reread shows no spinner. */
  keys: readonly string[]
  /** The screen's auto-save indicator (its message wording for a failed request). */
  auto: ReturnType<typeof useAutoSettings>
}>()

const { t } = useI18n()
const startup = useSystemStartup()
const present = computed(() => props.keys.some((key) => startup.item(key)))

// The capabilities may still be out when the screen mounts; read as soon as they allow it.
watchEffect(() => {
  if (startup.status.value === 'idle') void startup.ensure()
})

function retry() {
  void startup.ensure(true)
}
</script>
