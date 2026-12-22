<template>
  <MobileTreeMenuWindows v-if="menu.actions.pending.value" :actions="menu.actions" />
  <FlowBaseBranchDialog
    v-if="menu.baseBranch.value"
    :open="true"
    :project-id="menu.baseBranch.value.projectId"
    :group-id="menu.baseBranch.value.flowId"
    :still-valid="menu.baseBranch.value.stillValid"
    @close="menu.closeBaseBranch()"
    @saved="menu.baseBranchSaved()"
  />
</template>

<script setup lang="ts">
// The windows of a useMobileTreeMenu(): the Designer's own, each loaded when it is first opened.
import { defineAsyncComponent } from 'vue'
import { MobileTreeMenuWindows, type MobileTreeMenu } from './useMobileTreeMenu'

const FlowBaseBranchDialog = defineAsyncComponent(() => import('@/features/designer/fileMenu/FlowBaseBranchDialog.vue'))

defineProps<{ menu: MobileTreeMenu }>()
</script>
