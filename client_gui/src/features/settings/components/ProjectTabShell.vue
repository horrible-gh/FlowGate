<template>
  <div class="project-tab" data-test="project-tab">
    <aside class="pt-side">
      <label class="fgs-search pt-search">
        <SettingsIcon name="search" class="fgs-search-icon" />
        <input
          v-model="query"
          type="search"
          class="fgs-input"
          autocomplete="off"
          :placeholder="t('gui.project.dialog.search_placeholder')"
          :aria-label="t('gui.project.dialog.search_aria')"
          data-testid="project-tab-search"
        />
      </label>
      <div class="pt-tools">
        <label class="pt-check">
          <input
            type="checkbox"
            :checked="includeInactive"
            data-testid="project-include-inactive"
            @change="emit('update:includeInactive', ($event.target as HTMLInputElement).checked)"
          />
          {{ t('gui.settings.projects.include_inactive', { n: inactiveCount }) }}
        </label>
        <button type="button" class="fgs-link" :disabled="loading" data-testid="projects-refresh" @click="emit('refresh')">
          <SettingsIcon name="reset" size="sm" />{{ t('gui.settings.projects.refresh') }}
        </button>
      </div>
      <nav class="pt-list" :aria-label="t('gui.nav.projects.title')">
        <button
          v-for="p in shown"
          :key="p.project_id"
          type="button"
          class="pt-item"
          :class="{ on: p.project_id === selected?.project_id, dim: !p.is_active }"
          :aria-current="p.project_id === selected?.project_id ? 'true' : undefined"
          :data-project="p.project_id"
          @click="emit('choose', p.project_id)"
        >
          <SettingsIcon name="folder" size="sm" />
          <span class="name" :title="p.project_name">{{ p.project_name }}</span>
          <small v-if="!p.is_active">{{ t('gui.settings.projects.inactive') }}</small>
        </button>
        <p v-if="projects.length && !shown.length" class="fgs-muted pt-none" data-testid="project-tab-no-match">{{ t('gui.settings.no_match') }}</p>
      </nav>
    </aside>

    <main class="pt-main">
      <template v-if="selected">
        <header class="pt-head">
          <h1 :title="selected.project_name">{{ selected.project_name }}</h1>
          <button type="button" class="fgs-btn pri" :disabled="!selected.is_active" data-testid="project-open-designer" @click="emit('open')">
            {{ t('gui.settings.projects.open_in_designer') }}
          </button>
        </header>
        <nav class="fgs-chips pt-sections" :aria-label="selected.project_name">
          <RouterLink
            v-for="item in sections"
            :key="item.key"
            :to="item.to!"
            class="fgs-chip"
            :class="{ on: item.key === section }"
            :aria-current="item.key === section ? 'page' : undefined"
            :data-subnav="item.key"
          >{{ item.label }}</RouterLink>
        </nav>
      </template>
      <slot />
    </main>
  </div>
</template>

<script setup lang="ts">
// The frame of the project screens in the workspace's Project tab: the projects on the left in place of the settings
// navigation (SettingsShell, which the Settings tab and the dashboard keep), the chosen project's name and pages above
// the page itself. It only draws what ../views/ProjectSettingsLayout hands it; the name search is its own.
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useI18n } from 'vue-i18n'
import SettingsIcon from '../SettingsIcon.vue'
import type { ProjectRow } from '../types'
import type { SubnavItem } from './SettingsSubnav.vue'

const props = defineProps<{
  /** The rows the inactive filter leaves (the chosen project is always one of them). */
  projects: readonly ProjectRow[]
  selected: ProjectRow | null
  sections: readonly SubnavItem[]
  section: string | null
  includeInactive: boolean
  inactiveCount: number
  loading: boolean
}>()
const emit = defineEmits<{
  choose: [projectId: string]
  refresh: []
  /** Open the chosen project in the Designer. */
  open: []
  'update:includeInactive': [value: boolean]
}>()

const { t } = useI18n()
const query = ref('')
const shown = computed(() => {
  const q = query.value.trim().toLowerCase()
  return q ? props.projects.filter((p) => p.project_name.toLowerCase().includes(q)) : props.projects
})
</script>

<style scoped>
.project-tab {
  display: grid;
  grid-template-columns: 270px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  height: 100%;
  min-height: 0;
}

/* The list and the page scroll apart from each other. */
.pt-side {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 12px 10px 0;
  border-right: 1px solid var(--fg2-theme-line, #263d57);
  background: var(--fg2-side, #0a1a2c);
}

.pt-search {
  flex: none;
}

.pt-tools {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 10px;
  padding: 10px 2px;
}

.pt-check {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--fg2-theme-muted, #9db0c4);
  font-size: 12px;
}

.pt-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding-bottom: 12px;
}

.pt-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--fg2-theme-text-2, #9db0c4);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.pt-item .name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pt-item small {
  flex: none;
  color: var(--fg2-theme-muted, #70869f);
  font-size: 11px;
}

.pt-item:hover {
  background: var(--fg2-hover, #132b44);
  color: var(--fg2-theme-text, #e7f2ff);
}

.pt-item.on {
  background: var(--fg2-selected, #173a61);
  border-color: var(--fg2-accent, #265e9d);
  color: var(--fg2-theme-text, #eef7ff);
}

.pt-none {
  margin: 8px 10px;
  font-size: 12px;
}

.pt-main {
  min-width: 0;
  min-height: 0;
  overflow: auto;
  padding: 22px 28px 48px;
}

.pt-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 14px;
}

.pt-head h1 {
  flex: 1 1 auto;
  min-width: 0;
  margin: 0;
  overflow: hidden;
  font-size: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pt-head .fgs-btn {
  flex: none;
}

.pt-sections {
  margin-bottom: 14px;
}

/* FlowGate theme only (theme.css): the pages of a project are inner tabs. */
:where(:root[data-flowgate-theme]) .pt-sections .fgs-chip { border-radius: 8px; }
:where(:root[data-flowgate-theme]) .pt-sections .fgs-chip.on { box-shadow: inset 0 -2px 0 var(--fg2-accent, #6eb4ff); }
</style>
