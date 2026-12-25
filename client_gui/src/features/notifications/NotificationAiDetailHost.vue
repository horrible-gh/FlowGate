<template>
  <NotificationAiDetail v-if="item" :key="item.run_id" :item="item" @close="closeAiNotificationDetail" @open-document="openDocumentWindow($event)" />
</template>
<script setup lang="ts">
// draws the AI notification 「상세보기」 window apart from the notification popover
// (see aiNotificationDetailWindow.ts), so closing the popover never closes the window. The bell lists the runs of
// every project, so a project switch keeps the window too; the header going away or another person closes it.
import { computed, onBeforeUnmount, watch } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { openDocumentWindow } from '@/features/documentWindow/documentWindows'
import NotificationAiDetail from './NotificationAiDetail.vue'
import { aiNotificationDetail, closeAiNotificationDetail } from './aiNotificationDetailWindow'
const { user } = useCurrentUser()
const item = computed(() => aiNotificationDetail.value)
watch(() => user.value?.username ?? null, () => closeAiNotificationDetail())
onBeforeUnmount(closeAiNotificationDetail)
</script>
