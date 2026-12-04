<template>
  <div class="mpane" data-test="mobile-files-pane">
    <MobileHeader :title="t('title')" />
    <div class="mpane-body">
      <DesignerFileExplorer
        :project-id="ctx.state.flow?.projectId"
        :flow="ctx.flowRef.value"
        :refresh-token="refreshToken"
        readonly
        tap-to-open
      />
    </div>
  </div>
</template>

<script setup lang="ts">
// Files tab: the Designer's file tree of the open Flow, read only. A tap opens a file (a changed file shows its changes).
// `active`: the tab is shown; the tree is read again each time it comes back.
import { ref, watch } from 'vue'
import { DesignerFileExplorer } from '@/features/files'
import MobileHeader from '../MobileHeader.vue'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

const props = defineProps<{ active: boolean }>()

const ctx = useMobileContext()
const refreshToken = ref(0)
watch(() => props.active, (active) => {
  if (active) refreshToken.value += 1
})

const t = useMobileMessages('files', {
  ko: { title: '파일' },
  en: { title: 'Files' },
  ja: { title: 'ファイル' },
})
</script>

<style scoped>
.mpane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mpane-body {
  flex: 1 1 auto;
  min-height: 0;
}
</style>
