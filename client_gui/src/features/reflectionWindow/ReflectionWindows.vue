<template>
  <!-- every open Commit reflection window and Compare files window of this tab (mounted once, with the document windows). Both are
       modeless: the card screen stays usable while they are open. -->
  <ReflectionResultWindow v-for="win in resultWindows" :key="`result:${win.key}`" :win="win" />
  <ReflectionDiffWindow v-for="win in diffWindows" :key="`diff:${win.key}`" :win="win" />
</template>

<script setup lang="ts">
import ReflectionDiffWindow from './ReflectionDiffWindow.vue'
import ReflectionResultWindow from './ReflectionResultWindow.vue'
import { reflectionDiffWindowList, reflectionResultWindowList } from './reflectionWindows'

const resultWindows = reflectionResultWindowList()
const diffWindows = reflectionDiffWindowList()
</script>
