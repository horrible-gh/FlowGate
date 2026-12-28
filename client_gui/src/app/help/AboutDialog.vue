<template>
  <ModalShell :open="open" size="sm" close-on-backdrop @close="emit('close')">
    <template #header="{ titleId }">
      <h2 :id="titleId" class="about-title">{{ t('gui.designer.top.items.about') }}</h2>
    </template>
    <dl class="about-lines" data-test="about-dialog">
      <dt>{{ t('gui.help.version') }}</dt>
      <dd data-test="about-version">{{ version ? `v${version.app_version}` : '' }}</dd>
      <dt>{{ t('gui.help.build') }}</dt>
      <dd data-test="about-build">{{ version?.build_id ?? '' }}</dd>
    </dl>
    <template #footer>
      <div class="about-actions">
        <Button data-test="about-close" @click="emit('close')">{{ t('gui.common.close') }}</Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// The version and build of the running server, read each time the window opens (the server may have been updated).
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { readServerVersion, type ServerVersion } from '@/core/help/serverVersion'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; failed: [] }>()

const { t } = useI18n()
const version = ref<ServerVersion | null>(null)

watch(() => props.open, async (open) => {
  if (!open) return
  version.value = null
  try {
    version.value = await readServerVersion()
  } catch {
    if (props.open) emit('failed')
  }
}, { immediate: true })
</script>

<style scoped>
.about-title {
  margin: 0;
  padding: 20px 24px 8px;
  font-size: 16px;
}

.about-lines {
  display: grid;
  grid-template-columns: 70px minmax(0, 1fr);
  gap: 8px;
  margin: 0;
  font-size: 13px;
}

.about-lines dt {
  color: var(--fg2-muted);
}

.about-lines dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.about-actions {
  display: flex;
  justify-content: flex-end;
  padding: 14px 24px 20px;
}
</style>
