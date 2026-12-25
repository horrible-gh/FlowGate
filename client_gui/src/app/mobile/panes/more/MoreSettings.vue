<template>
  <MoreProject v-if="project" @back="project = false" />
  <PhoneSettings v-else @back="emit('back')" @project="project = true" @tools="emit('tools')" />
</template>

<script setup lang="ts">
// More › Settings: the settings screens (settings/PhoneSettings.vue). Its project scope is More › Projects itself, and
// back from there returns to the settings.
import { ref } from 'vue'
import MoreProject from './MoreProject.vue'
import PhoneSettings from './settings/PhoneSettings.vue'

const emit = defineEmits<{ back: []; tools: [] }>()

const project = ref(false)
</script>
