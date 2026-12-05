<template>
  <component
    :is="interactive ? 'button' : 'div'"
    :type="interactive ? 'button' : undefined"
    class="gx-file"
    :class="{ 'is-static': !interactive }"
    :title="interactive ? t('gui.git.file.open_diff') : undefined"
    :data-path="path"
    @click="interactive && emit('select')"
  >
    <span
      v-if="letter"
      class="gx-file-st"
      :class="`st-${letter === '?' ? 'u' : letter.toLowerCase()}`"
    >{{ letter }}</span>
    <span
      v-else
      class="gx-file-st st-unknown"
      :title="t('gui.git.file.unknown')"
      :aria-label="t('gui.git.file.unknown')"
    >·</span>
    <span class="gx-file-nm">{{ path }}</span>
    <span v-if="interactive" class="gx-file-go" aria-hidden="true">±</span>
  </component>
</template>

<script setup lang="ts">
// one Git file row: state letter (or the "status unknown" mark) + path.
// Selecting it only raises the diff intent; the diff itself is the Center's (0033-D §4.7).
import { useI18n } from 'vue-i18n'
import type { GitFileLetter } from './types'

// `interactive` false: the row is a plain line (no diff to open on this screen, e.g. a phone / tablet has no Designer centre).
withDefaults(defineProps<{ path: string; letter: GitFileLetter | null; interactive?: boolean }>(), { interactive: true })
const emit = defineEmits<{ select: [] }>()
const { t } = useI18n()
</script>
