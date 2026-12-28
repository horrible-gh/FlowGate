<template>
  <Button variant="primary" v-bind="$attrs" :disabled="readOnly || !projectId" @click="openConnect">{{ t('gui.git.connect.settings') }}</Button>
  <GitConnectWindow v-bind="connectWindow" />
</template>

<script setup lang="ts">
// `Git settings`: the button with the connection window behind it, for the screens outside the panel (the project's Git
// settings, the Git station). The screen says whether the person may change the settings; the server checks it again.
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import GitConnectWindow from './GitConnectWindow.vue'
import { useGitConnect } from './gitConnect'
import type { GitSource } from './gitSource'
import './gitPanelConnect.css'

defineOptions({ inheritAttrs: false })
const props = defineProps<{ projectId: string | null; readOnly?: boolean; source?: GitSource }>()
/** The settings or the repository may have changed: the screen reads them again. */
const emit = defineEmits<{ changed: [] }>()

const { t } = useI18n({ useScope: 'global' })
const { connectWindow, openConnect } = useGitConnect({
  projectId: () => props.projectId,
  readOnly: () => props.readOnly,
  source: props.source,
  changed: () => emit('changed'),
})
</script>
