<template>
  <!-- A join card's reflection: the same line as a work card's, on its own (no document line stands above it). -->
  <ReflectionLine v-if="visible" :target="target" :editable="false" alone />
</template>

<script setup lang="ts">
import { toRef } from 'vue'
import type { InspectorTarget } from '../../inspectorTarget'
import { ReflectionLine } from '../../openDocument'
import { useJoinReflectionVisible } from './useJoinReflection'

const props = defineProps<{ target: InspectorTarget }>()
const visible = useJoinReflectionVisible(toRef(props, 'target'))
</script>
