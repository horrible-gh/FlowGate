<template>
  <div class="all-projects" data-card="all-projects">
    <div class="fgs-bar">
      <div class="fgs-chips" role="group" :aria-label="t('gui.settings.projects.fields.status')">
        <button
          v-for="f in FILTERS"
          :key="f"
          type="button"
          class="fgs-chip"
          :class="{ on: filter === f }"
          :aria-pressed="filter === f"
          :data-filter="f"
          @click="filter = f"
        >
          {{ t(`gui.settings.projects.filters.${f}`) }} <span class="n">{{ counts[f] }}</span>
        </button>
      </div>
    </div>
    <div class="fgs-dtable" style="--cols: minmax(140px, 1fr) minmax(160px, 1.3fr) minmax(180px, 2fr) 90px minmax(140px, 1.3fr) 24px">
      <div class="fgs-dtr head">
        <span>{{ t('gui.settings.projects.fields.id') }}</span>
        <span>{{ t('gui.settings.projects.fields.name') }}</span>
        <span>{{ t('gui.settings.projects.fields.description') }}</span>
        <span>{{ t('gui.settings.projects.fields.status') }}</span>
        <span>{{ t('gui.settings.projects.fields.modules') }}</span>
        <span />
      </div>
      <RouterLink
        v-for="p in shown"
        :key="p.project_id"
        :to="rowTo(p)"
        class="fgs-dtr row"
        :class="{ dim: !p.is_active }"
        :data-project-row="p.project_id"
      >
        <span class="mono">{{ p.project_id }}</span>
        <b class="name" :title="p.project_name">{{ p.project_name }}</b>
        <span class="desc" :title="p.description || undefined">{{ p.description || '—' }}</span>
        <span><span class="fgs-pill" :class="p.is_active ? 'ok' : 'off'">{{ t(p.is_active ? 'gui.settings.projects.active' : 'gui.settings.projects.inactive') }}</span></span>
        <span class="mods" :title="moduleNames(p) || undefined">{{ moduleNames(p) || '—' }}</span>
        <span class="fgs-chev"><SettingsIcon name="chev" size="sm" /></span>
      </RouterLink>
      <div v-if="!shown.length" class="fgs-dtr row static" data-testid="projects-no-match">
        <span class="fgs-muted">{{ t('gui.settings.no_match') }}</span>
      </div>
    </div>
    <div class="fgs-tablefoot">{{ t('gui.settings.projects.readonly_hint') }}</div>
  </div>
</template>

<script setup lang="ts">
// The table of every project (active and inactive) that the project selection screen shows a system
// administrator before a project is chosen. It draws the rows its parent already read with
// GET /projects?status=all (./useProjectList), so loading, failure, empty list and a lost session
// stay the parent's handling. The all / active / inactive filter is this table's own display rule:
// choosing one sends no request, and nothing here reads a project's Root or Git. A row opens the
// address the parent gives for it (the first section the person may open in that project). There is
// no create, archive / restore or delete: no button and no request for them.
import { computed, ref } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import { useI18n } from 'vue-i18n'
import SettingsIcon from '../SettingsIcon.vue'
import type { ProjectRow } from '../types'

type Filter = 'all' | 'active' | 'inactive'
const FILTERS: readonly Filter[] = ['all', 'active', 'inactive']

const props = defineProps<{
  projects: readonly ProjectRow[]
  rowTo: (project: ProjectRow) => RouteLocationRaw
}>()

const { t } = useI18n()
const filter = ref<Filter>('all')
const moduleNames = (p: ProjectRow): string => p.modules.map((m) => m.name).join(', ')

const counts = computed<Record<Filter, number>>(() => {
  const active = props.projects.filter((p) => p.is_active).length
  return { all: props.projects.length, active, inactive: props.projects.length - active }
})

const shown = computed(() =>
  props.projects.filter((p) => filter.value === 'all' || p.is_active === (filter.value === 'active')))
</script>

<style scoped>
.fgs-bar {
  margin-bottom: 12px;
}

.mono {
  font-family: var(--fg2-font-mono, ui-monospace, monospace);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.name {
  /* A long project name stays on one line and ends with an ellipsis instead of wrapping into the next cell. */
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.desc,
.mods {
  color: var(--fg2-theme-muted, #9fb3c9);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

a.fgs-dtr {
  color: inherit;
  text-decoration: none;
}
</style>
