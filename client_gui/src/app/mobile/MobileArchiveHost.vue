<template>
  <ConfirmDialog
    :open="dialog !== null"
    :title="dialog?.title ?? ''"
    :message="dialog?.message ?? ''"
    :confirm-label="dialog?.confirmLabel"
    :cancel-label="dialog?.cancelLabel"
    touch-targets
    @confirm="archive.confirm()"
    @cancel="archive.cancel()"
  >
    <template #message><span class="marchive-confirm" :class="{ 'is-tablet': tablet }" hidden /></template>
  </ConfirmDialog>
  <ToastHost :toasts="archive.toasts.value" :dismiss-label="t('gui.common.close')" :placement="placement" :position="position" @dismiss="archive.dismissToast" />
</template>

<script setup lang="ts">
// The confirmation and the toasts of a useMobileArchive(): the confirmation spans the phone screen and is a 400px
// window in the middle of a tablet.
import { computed, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import ToastHost, { type ToastHostPlacement, type ToastHostPosition } from '@/components/ui/ToastHost.vue'
import { MOBILE_TABLET_CHROME } from './mobileContext'
import type { MobileArchive } from './useMobileArchive'

const props = withDefaults(defineProps<{ archive: MobileArchive; placement?: ToastHostPlacement; position?: ToastHostPosition | null }>(), {
  placement: 'bottom-right',
  position: null,
})

const { t } = useI18n({ useScope: 'global' })
const chrome = inject(MOBILE_TABLET_CHROME, null)
const tablet = computed(() => chrome?.visible === true)
const dialog = computed(() => props.archive.confirmDialog.value)
</script>

<style scoped>
:global(.ui-modal-overlay:has(.marchive-confirm:not(.is-tablet))) {
  padding: 12px;
}

:global(.ui-modal-surface.ui-confirm-surface:has(.marchive-confirm:not(.is-tablet))) {
  max-width: none;
}

:global(.ui-modal-surface.ui-confirm-surface:has(.marchive-confirm.is-tablet)) {
  max-width: 400px;
}
</style>
