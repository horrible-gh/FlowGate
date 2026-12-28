<template>
  <div class="station-project" @mousedown.stop>
    <Select class="station-project-pick" :model-value="projectId" :options="projects" :aria-label="t('gui.git.station.project')" data-test="station-project" @update:model-value="emit('choose', $event)" />
    <GitSettingsButton class="station-project-settings" size="sm" :project-id="projectId" :read-only="capabilities.refusal('project.settings.edit') !== null" data-test="station-git-settings" @changed="emit('changed')" />
  </div>
</template>

<script setup lang="ts">
// The project of the Git station and its Git settings, for the header of the Git tab and the title bar of the small
// window. The list is the open projects, as in the New Flow dialog.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCapabilities } from '@shared/permissions/capabilities'
import Select from '@/components/ui/Select.vue'
import { GitSettingsButton } from '@/features/git'
import { useProjectStore } from '@/features/project'

const props = defineProps<{ projectId: string }>()
const emit = defineEmits<{ choose: [projectId: string]; changed: [] }>()

const { t } = useI18n({ useScope: 'global' })
const projectStore = useProjectStore()
const capabilities = useCapabilities(() => props.projectId)
const projects = computed(() => {
  const open = projectStore.openProjectIds
  const ids = open.includes(props.projectId) ? open : [props.projectId, ...open]
  return ids.map((id) => ({ value: id, label: projectStore.projectNameOf(id) || id }))
})
</script>

<style scoped>
.station-project { display:flex; flex:1; align-items:center; gap:8px; min-width:0; cursor:default }
.station-project .station-project-pick { flex:0 1 auto; width:auto; max-width:160px; height:var(--fg2-control-h-sm); font-size:12px; text-overflow:ellipsis }
.station-project .station-project-settings { flex:none; margin-left:auto }
</style>
