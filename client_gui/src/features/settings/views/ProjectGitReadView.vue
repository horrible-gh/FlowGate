<template>
  <section class="fgs-panel" data-panel="project-git">
    <div class="fgs-phead">
      <span class="fgs-tico"><SettingsIcon name="code" size="lg" /></span>
      <div class="fgs-ptitle">
        <h2>{{ t('gui.settings.project_nav.git') }}</h2>
        <p><b>{{ project.project_name }}</b> · {{ t('gui.settings.page_sub.project_git') }}</p>
      </div>
      <div class="fgs-push">
        <button type="button" class="fgs-btn sm" :disabled="loading" data-testid="git-refresh" @click="reload">
          <SettingsIcon name="reset" size="sm" />{{ t('gui.settings.projects.refresh') }}
        </button>
        <GitSettingsButton size="sm" :project-id="project.project_id" :read-only="!canEdit" data-testid="git-settings-open" @changed="onSaved" />
      </div>
    </div>

    <div class="fgs-panel-body">
      <LoadingState v-if="loading" :label="t('gui.common.loading')" data-testid="git-loading" />
      <ErrorState v-else-if="error" :title="t(`gui.settings.projects.errors.git_${error.kind}`)" :message="error.message" data-testid="git-error">
        <template #action>
          <Button variant="secondary" data-testid="git-retry" @click="load">{{ t('gui.common.retry') }}</Button>
        </template>
      </ErrorState>
      <template v-else-if="view">
        <EmptyState
          v-if="!view.configured"
          :title="t('gui.settings.projects.git.unconfigured')"
          :description="t('gui.settings.projects.git.unconfigured_hint')"
          data-testid="git-unconfigured"
        />
        <div v-else class="fgs-card" data-card="project-git">
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.repo_url') }}</div>
            <div class="v mono" data-testid="git-repo-url">{{ view.config.repo_url }}</div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.provider') }}</div>
            <div class="v" data-testid="git-provider">{{ view.config.provider }}</div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.enabled') }}</div>
            <div class="v" data-testid="git-enabled">
              <span class="fgs-pill" :class="view.config.enabled ? 'ok' : 'off'">{{ t(view.config.enabled ? 'gui.settings.projects.git.on' : 'gui.settings.projects.git.off') }}</span>
            </div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.base_branch') }}</div>
            <div class="v mono" data-testid="git-base-branch">{{ view.config.base_branch }}</div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.finalize_action') }}</div>
            <div class="v" data-testid="git-finalize-action">{{ finalizeLabel(view.config.default_finalize_action) }}</div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.author_name') }}</div>
            <div class="v" data-testid="git-author-name">
              <template v-if="view.config.author_name !== null">{{ view.config.author_name }}</template>
              <span v-else class="fgs-muted">{{ t('gui.settings.projects.git.author_default') }}</span>
            </div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.author_email') }}</div>
            <div class="v" data-testid="git-author-email">
              <template v-if="view.config.author_email !== null">{{ view.config.author_email }}</template>
              <span v-else class="fgs-muted">{{ t('gui.settings.projects.git.author_default') }}</span>
            </div>
          </div>
          <div class="fgs-line">
            <div class="k">{{ t('gui.settings.projects.git.secret') }}</div>
            <div class="v" data-testid="git-secret">
              <span class="fgs-pill" :class="view.config.has_secret ? 'ok' : 'off'">{{ t(view.config.has_secret ? 'gui.settings.projects.git.secret_set' : 'gui.settings.projects.git.secret_unset') }}</span>
            </div>
          </div>
        </div>
      </template>
      <ProjectCommitMessageCard ref="commitMessage" :key="project.project_id" class="commit-message" :project-id="project.project_id" :can-edit="canEdit" />
    </div>
  </section>
</template>

<script setup lang="ts">
// Project › Git: the saved values, read with GET /projects/{project_id}/git/config, and `Git settings`, which opens the
// connection window of features/git. The button stays with an unconfigured or unreadable project, so it can be set here.
// configured=false with config=null is Not configured — shown apart from a failed read (401 / 403 / 500 …),
// which is never shown as Not configured. For a configured project: repository, provider, enabled, base
// branch, default finalize action, author name / email and whether a secret is registered. The
// secret itself (or its masked form) is never shown or restored; the connection test, the save and the
// repository preparation are the window's. Below the connection, the commit message style of the project
// (../components/ProjectCommitMessageCard) is the panel's one input: it has its own read and its own save,
// so it shows with Git not configured or unreadable too, and a failure of one does not hide the other.
// Answers of an earlier project or an ended session are dropped (the layout remounts this view per project).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import { GitSettingsButton } from '@/features/git'
import SettingsIcon from '../SettingsIcon.vue'
import { getProjectGitConfig } from '../api'
import { refusalReason, useAccessLists } from '../capabilities'
import ProjectCommitMessageCard from '../components/ProjectCommitMessageCard.vue'
import { readErrorOf, type ReadError } from '../components/useProjectList'
import { STALE, useLiveRequests } from '../components/useLiveRequests'
import type { ProjectGitConfig, ProjectGitConfigView, ProjectRow } from '../types'

const props = defineProps<{ project: ProjectRow }>()

const FINALIZE_ACTIONS: readonly string[] = ['merge', 'push', 'wait']

const { t, te } = useI18n()
// The answer the project list came with; the button is off only on a refusal, and the server checks the save again.
const { projects } = useAccessLists()
const canEdit = computed(() => {
  const row = projects.value.find((item) => item.project_id === props.project.project_id)
  return refusalReason(row?.capabilities, 'project.settings.edit') === null
})
const view = ref<ProjectGitConfigView | null>(null)
const loading = ref(false)
const error = ref<ReadError | null>(null)
const commitMessage = ref<InstanceType<typeof ProjectCommitMessageCard> | null>(null)

const requests = useLiveRequests(() => {
  view.value = null
  loading.value = false
  error.value = null
})

const nullableText = (value: unknown) => value === null || typeof value === 'string'

function isConfig(value: unknown, projectId: string): value is ProjectGitConfig & { project_id: string } {
  const c = value as (Partial<ProjectGitConfig> & { project_id?: unknown }) | null
  return !!c && c.project_id === projectId && typeof c.repo_url === 'string' && typeof c.provider === 'string'
    && typeof c.enabled === 'boolean' && typeof c.base_branch === 'string' && typeof c.default_finalize_action === 'string'
    && nullableText(c.author_name) && nullableText(c.author_email) && typeof c.has_secret === 'boolean'
}

/** Only the fields this screen shows are kept; the masked secret and the rest stay out of memory. */
function toView(body: unknown, projectId: string): ProjectGitConfigView | null {
  const b = body as { configured?: unknown; config?: unknown } | null
  if (!b || typeof b.configured !== 'boolean') return null
  if (!b.configured) return b.config === null ? { configured: false, config: null } : null
  if (!isConfig(b.config, projectId)) return null
  const c = b.config
  return {
    configured: true,
    config: {
      repo_url: c.repo_url,
      provider: c.provider,
      enabled: c.enabled,
      base_branch: c.base_branch,
      default_finalize_action: c.default_finalize_action,
      author_name: c.author_name,
      author_email: c.author_email,
      has_secret: c.has_secret,
    },
  }
}

function finalizeLabel(action: string): string {
  const key = `gui.settings.projects.git.finalize.${action}`
  return FINALIZE_ACTIONS.includes(action) && te(key) ? `${t(key)} (${action})` : action
}

/** Saved in the window: this screen and the Designer's Git tab read it again. */
function onSaved(): void {
  void load()
  designerTaskbarPort.gitChanged?.()
}

/** Reload: the connection and the commit message style, each on its own. */
function reload(): void {
  void load()
  void commitMessage.value?.load()
}

/** The GET (first load, Reload, Retry, after a save). It never calls another path. */
async function load() {
  // No token or no administrator access any more: nothing is sent, and every project view is ended.
  const at = requests.begin()
  if (at === null) return
  const projectId = props.project.project_id
  loading.value = true
  error.value = null
  try {
    const next = toView(await requests.live(at, getProjectGitConfig(projectId)), projectId)
    if (!next) throw new Error(t('gui.settings.projects.errors.bad_response'))
    view.value = next
  } catch (err) {
    if (err === STALE) return
    view.value = null
    error.value = readErrorOf(err)
  } finally {
    if (at === requests.current()) loading.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<style scoped>
.v.mono {
  font-family: var(--fg2-font-mono, ui-monospace, monospace);
  word-break: break-all;
}

/* The state above it (loading, error, not configured) has no space of its own below. */
.commit-message {
  margin-top: 16px;
}
</style>
