<template>
  <!-- the change type's badge of the 반영결과 screens (M 수정 / A 추가 / D 삭제), filled in its colour as the 시안 v2's;
       with `count` it is a summary badge ("M4"). Display only. -->
  <span class="reflection-change-badge" :class="`is-${type}`" :data-change="type">{{ type }}{{ count ?? '' }}</span>
</template>

<script setup lang="ts">
import type { ReflectionChangeType } from './reflectionApi'

defineProps<{ type: ReflectionChangeType; count?: number | null }>()
</script>

<style scoped>
.reflection-change-badge {
  display: inline-block;
  flex: 0 0 auto;
  min-width: 18px;
  padding: 0 4px;
  border-radius: 4px;
  color: #111;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
  text-align: center;
}

.reflection-change-badge.is-M { background: #e0b23f; }
.reflection-change-badge.is-A { background: #3fb37f; }
.reflection-change-badge.is-D { background: #e05a5a; }
</style>
