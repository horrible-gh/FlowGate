<template>
  <component :is="embedded ? 'div' : SettingsShell" :scope="embedded ? undefined : 'me'" :class="{ 'me-security-embedded': embedded }">
    <template #nav>
      <SettingsSubnav :items="meNav" active="security" />
    </template>

    <section class="fgs-panel" data-panel="me-security">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="shield" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.me_nav.security') }}</h2>
          <p>{{ t('gui.settings.page_sub.me_security') }}</p>
        </div>
      </div>

      <div class="fgs-panel-body">
        <!-- an OS user has no FlowGate password (the server refuses with 409 os_user_no_password). -->
        <div v-if="isOsUser" class="fgs-sec" data-card="password-os">
          <div class="fgs-rows">
            <div class="fgs-row">
              <div class="fgs-row-label">
                <strong>{{ t('gui.settings.self.security.password') }}</strong>
                <small data-testid="password-os">{{ t('gui.settings.self.security.os_password') }}</small>
              </div>
            </div>
          </div>
        </div>
        <!-- Password change: POST /auth/password/change. Clicking Change opens the inputs. -->
        <div v-else class="fgs-sec">
          <form class="fgs-rows" data-card="password" novalidate @submit.prevent="submitPassword">
            <div class="fgs-row">
              <div class="fgs-row-label">
                <strong>{{ t('gui.settings.self.security.password') }}</strong>
                <small>{{ t('gui.settings.self.security.password_hint') }}</small>
              </div>
              <div class="fgs-row-ctrl">
                <span v-if="passwordDone && !passwordOpen" class="fgs-muted" data-testid="password-done">{{ t('gui.settings.self.security.password_changed') }}</span>
                <button type="button" class="fgs-btn sm" :disabled="passwordBusy" :aria-expanded="passwordOpen ? 'true' : 'false'" data-testid="password-open" @click="togglePassword">
                  {{ passwordOpen ? t('gui.common.cancel') : t('gui.settings.self.security.password_open') }}
                </button>
              </div>
            </div>
            <template v-if="passwordOpen">
              <div class="fgs-row sub">
                <div class="fgs-row-label"><label for="me-current-password">{{ t('gui.settings.self.security.current_password') }}</label></div>
                <div class="fgs-row-ctrl">
                  <input id="me-current-password" v-model="password.current" class="fgs-input" type="password" autocomplete="current-password" :disabled="passwordBusy" data-testid="current-password" />
                </div>
              </div>
              <div class="fgs-row sub">
                <div class="fgs-row-label"><label for="me-new-password">{{ t('gui.settings.self.security.new_password') }}</label></div>
                <div class="fgs-row-ctrl">
                  <input id="me-new-password" v-model="password.next" class="fgs-input" type="password" autocomplete="new-password" :disabled="passwordBusy" data-testid="new-password" />
                </div>
              </div>
              <div class="fgs-row sub">
                <div class="fgs-row-label"><label for="me-confirm-password">{{ t('gui.settings.self.security.confirm_password') }}</label></div>
                <div class="fgs-row-ctrl">
                  <input id="me-confirm-password" v-model="password.confirm" class="fgs-input" type="password" autocomplete="new-password" :disabled="passwordBusy" data-testid="confirm-password" />
                </div>
              </div>
              <div class="fgs-row sub">
                <div class="fgs-row-label">
                  <div v-if="passwordError" class="fgs-error" role="alert" data-testid="password-error">
                    {{ passwordError }}
                    <ul v-if="passwordViolations.length" class="violations">
                      <li v-for="violation in passwordViolations" :key="violation">{{ violation }}</li>
                    </ul>
                  </div>
                  <span v-else-if="passwordDone" class="fgs-muted" data-testid="password-done">{{ t('gui.settings.self.security.password_changed') }}</span>
                </div>
                <div class="fgs-row-ctrl">
                  <button type="submit" class="fgs-btn pri sm" :disabled="!passwordReady" data-testid="password-submit">
                    {{ passwordBusy ? t('gui.settings.saving') : t('gui.settings.self.security.password_submit') }}
                  </button>
                </div>
              </div>
            </template>
          </form>
        </div>

        <!-- Sign-in sessions: GET /auth/sessions, DELETE /auth/sessions/{sid}, POST revoke-others, logout for the current session -->
        <div class="fgs-sec" data-card="sessions">
          <div class="fgs-sec-head">
            <h3>{{ t('gui.settings.self.security.sessions') }}</h3>
            <div class="meta">
              <button
                v-if="sessions && others.length"
                type="button"
                class="fgs-btn sm ghost"
                :disabled="busy"
                data-testid="revoke-others"
                @click="confirmOthers = true"
              >
                <SettingsIcon name="logout" size="sm" />{{ t('gui.settings.self.security.revoke_others') }}
              </button>
            </div>
          </div>

          <div v-if="actionError" class="fgs-note bad" role="alert"><SettingsIcon name="info" size="sm" /><span data-testid="sessions-error">{{ actionError }}</span></div>
          <div v-else-if="actionNotice" class="fgs-note ok"><SettingsIcon name="check" size="sm" /><span data-testid="sessions-notice">{{ actionNotice }}</span></div>

          <LoadingState v-if="loading && !sessions" inline size="sm" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="loadError" compact :title="t('gui.settings.self.errors.sessions_failed')" :message="loadError" data-testid="sessions-load-error">
            <template #action>
              <Button variant="secondary" @click="loadSessions">{{ t('gui.common.retry') }}</Button>
            </template>
          </ErrorState>
          <div v-else-if="sessions && !sessions.length" class="fgs-rows">
            <EmptyState compact :title="t('gui.settings.self.security.sessions_empty')" data-testid="sessions-empty" />
          </div>
          <PhoneList v-else-if="sessions && phone" :items="sessions" :item-key="(session) => session.session_id" :name="deviceOf" :sub="(session) => relativeTime(session.last_used_at, locale)" :value="(session) => (session.is_current ? t('gui.settings.self.security.current') : session.ip_display || '')" @select="actionError = ''">
            <template #detail="{ item: session }">
              <dl class="fgs-kv" :data-session="session.session_id">
                <div><dt>{{ t('gui.settings.self.security.col_ip') }}</dt><dd>{{ session.ip_display || '—' }}</dd></div>
                <div><dt>{{ t('gui.settings.self.security.last_used') }}</dt><dd>{{ formatDate(session.last_used_at) }}</dd></div>
              </dl>
              <div>
                <button v-if="session.is_current" type="button" class="fgs-btn" :disabled="busy" data-testid="logout-current" @click="signOut">{{ t('gui.settings.self.security.sign_out_here') }}</button>
                <button v-else type="button" class="fgs-btn" :disabled="busy" data-testid="revoke-session" @click="revoke(session.session_id)">{{ t('gui.settings.self.security.sign_out') }}</button>
              </div>
              <!-- The line above the list is behind this window. -->
              <span v-if="actionError" class="fgs-error" role="alert" data-testid="session-detail-error">{{ actionError }}</span>
            </template>
          </PhoneList>
          <div v-else-if="sessions" class="fgs-table-wrap">
            <table class="fgs-t">
              <thead>
                <tr>
                  <th>{{ t('gui.settings.self.security.col_device') }}</th>
                  <th>{{ t('gui.settings.self.security.col_ip') }}</th>
                  <th>{{ t('gui.settings.self.security.last_used') }}</th>
                  <th class="r" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="session in sessions" :key="session.session_id" :data-session="session.session_id">
                  <td>
                    <div class="fgs-who">
                      <span class="fgs-sq local"><SettingsIcon name="monitor" size="sm" /></span>
                      <strong>{{ deviceOf(session) }}</strong>
                    </div>
                  </td>
                  <td class="fgs-muted">{{ session.ip_display || '—' }}</td>
                  <td class="fgs-muted" :title="formatDate(session.last_used_at)">{{ relativeTime(session.last_used_at, locale) }}</td>
                  <td class="r">
                    <span v-if="session.is_current" class="fgs-badge teal" data-testid="session-current">{{ t('gui.settings.self.security.current') }}</span>
                    <button
                      v-if="session.is_current"
                      type="button"
                      class="fgs-link"
                      :disabled="busy"
                      data-testid="logout-current"
                      @click="signOut"
                    >
                      {{ t('gui.settings.self.security.sign_out_here') }}
                    </button>
                    <button
                      v-else
                      type="button"
                      class="fgs-link"
                      :disabled="busy"
                      data-testid="revoke-session"
                      @click="revoke(session.session_id)"
                    >
                      {{ t('gui.settings.self.security.sign_out') }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </section>

    <!-- Confirm signing out all other sessions: cancel sends no requests -->
    <ModalShell :open="confirmOthers" size="sm" :aria-label="t('gui.settings.self.security.revoke_others_title')" @close="confirmOthers = false">
      <div class="confirm">
        <div class="conf-ico danger"><SettingsIcon name="logout" size="xl" /></div>
        <div class="conf-who">{{ t('gui.settings.self.security.revoke_others_title') }}</div>
        <div class="effects">
          <span class="effect bad"><SettingsIcon name="logout" size="sm" />{{ t('gui.settings.self.security.effect_others_end', { count: others.length }) }}</span>
          <span class="effect good"><SettingsIcon name="check" size="sm" />{{ t('gui.settings.self.security.effect_current_kept') }}</span>
        </div>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" data-testid="confirm-cancel" @click="confirmOthers = false">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn danger" :disabled="busy" data-testid="confirm-ok" @click="revokeOthers">{{ t('gui.settings.self.security.revoke_others') }}</button>
        </div>
      </template>
    </ModalShell>
  </component>
</template>

<script setup lang="ts">
// My Settings › Security · Sessions, carried over from v0.1's
// SecuritySessionsView on the same /auth contract:
//
// - GET /auth/sessions lists the active sessions. Another session is ended with
//   DELETE /auth/sessions/{sid} (a 404 means it was already gone); the current one is never
//   DELETEd (the server answers 409) — it is ended by the existing POST /auth/logout.
//   "다른 세션 모두 로그아웃" is POST /auth/sessions/revoke-others after an explicit confirmation.
//   Every action re-reads the list, so what is shown is what the server holds.
// - POST /auth/password/change with the current password; the server checks it and, on success,
//   ends every other session, which the re-read list then shows.
// - Two-factor authentication is not on this screen: no self-service API reports the signed-in person's TOTP
//   state, and POST /auth/totp/setup would replace an existing secret. The administrator routes
//   (/users/{uid}, /system/users/{id}/tfa-reset) are never used here.
// A failure, a cancellation or a 401 is never shown as a success.
// `embedded` draws the same panel without the settings page frame, for the Designer window.
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { logout } from '@/core/auth/logout'
import { useCurrentUser } from '@/core/auth/currentUser'
import { readSignInMethod } from '@shared/auth'
import SettingsIcon from '../SettingsIcon.vue'
import { relativeTime } from '../format'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneFrame } from '../components/phoneFrame'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useMeNav } from '../components/meNav'
import { changePassword, listSessions, MeRequestError, revokeOtherSessions, revokeSession, type AuthSession } from '../meApi'

defineProps<{ embedded?: boolean }>()

const { t, locale } = useI18n()
const meNav = useMeNav()
const phone = usePhoneFrame() !== null
const { user: me } = useCurrentUser()
/**
 * This person signs in with an OS account: no password change here. /auth/me's `auth_source` decides when the
 * server sends it; otherwise the route this browser signed in through (/auth/os-login = OS account) does.
 */
const isOsUser = computed(() => {
  const source = me.value?.authSource
  return source ? source === 'os' : readSignInMethod() === 'os'
})

const sessions = ref<AuthSession[] | null>(null)
const others = computed(() => (sessions.value ?? []).filter((session) => !session.is_current))
const loading = ref(true)
const loadError = ref('')
const busy = ref(false)
const actionError = ref('')
const actionNotice = ref('')
const confirmOthers = ref(false)

const deviceOf = (session: AuthSession) => session.device_label || t('gui.settings.self.security.unknown_device')

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

async function loadSessions() {
  loading.value = true
  loadError.value = ''
  try {
    sessions.value = await listSessions()
  } catch (err) {
    sessions.value = null
    loadError.value = err instanceof Error ? err.message : String(err)
  } finally {
    loading.value = false
  }
}

async function revoke(sessionId: string) {
  if (busy.value) return
  busy.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    await revokeSession(sessionId)
    actionNotice.value = t('gui.settings.self.security.revoked_one')
  } catch (err) {
    if (err instanceof MeRequestError && err.status === 404) actionNotice.value = t('gui.settings.self.security.session_gone')
    else actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
    await loadSessions()
  }
}

async function revokeOthers() {
  if (busy.value) return
  busy.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    const result = await revokeOtherSessions()
    const count = typeof result?.revoked_count === 'number' ? result.revoked_count : null
    actionNotice.value = count === null ? t('gui.settings.self.security.revoked_one') : t('gui.settings.self.security.revoked_others', { count })
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
    confirmOthers.value = false
    await loadSessions()
  }
}

async function signOut() {
  if (busy.value) return
  busy.value = true
  await logout()
}

const password = reactive({ current: '', next: '', confirm: '' })
const passwordBusy = ref(false)
const passwordError = ref('')
const passwordViolations = ref<string[]>([])
const passwordDone = ref(false)
const passwordOpen = ref(false)
const passwordReady = computed(() => !passwordBusy.value && Boolean(password.current && password.next && password.confirm))

/** Change opens the three inputs; Cancel closes them and forgets what was typed (nothing is sent). */
function togglePassword() {
  if (passwordBusy.value) return
  passwordOpen.value = !passwordOpen.value
  password.current = ''
  password.next = ''
  password.confirm = ''
  passwordError.value = ''
  passwordViolations.value = []
  if (passwordOpen.value) passwordDone.value = false
}

async function submitPassword() {
  if (!passwordReady.value) return
  passwordError.value = ''
  passwordViolations.value = []
  passwordDone.value = false
  if (password.next !== password.confirm) {
    passwordError.value = t('gui.settings.self.security.mismatch')
    return
  }
  passwordBusy.value = true
  try {
    await changePassword(password.current, password.next)
    password.current = ''
    password.next = ''
    password.confirm = ''
    passwordDone.value = true
    // The server has ended every other session; show the list it now holds.
    await loadSessions()
  } catch (err) {
    passwordError.value = err instanceof Error ? err.message : String(err)
    passwordViolations.value = err instanceof MeRequestError ? err.violations : []
  } finally {
    passwordBusy.value = false
  }
}

onMounted(loadSessions)
</script>

<style scoped>
.fgs-t td.r {
  white-space: nowrap;
}

.fgs-t td.r .fgs-badge {
  margin-right: 6px;
}

.violations {
  margin: 6px 0 0;
  padding-left: 18px;
}

.confirm {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 10px 0 4px;
  text-align: center;
}

.conf-ico {
  width: 64px;
  height: 64px;
  border-radius: var(--fg2-theme-r-box, 18px);
  display: grid;
  place-items: center;
}

.conf-ico.danger { background: var(--fg2-theme-danger-bg, #2a1419); color: var(--fg2-theme-danger, #ff8c94); }

.conf-who {
  font-size: var(--fg2-theme-fs-title, 15px);
  font-weight: 700;
}

.effects {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: center;
}

.effect {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--fg2-theme-line-strong, #35516d);
  border-radius: 999px;
  padding: 5px 10px;
  font-size: 12px;
  color: var(--fg2-theme-text-2, #b9c9da);
}

.effect.bad { border-color: var(--fg2-theme-danger-line, #74313a); color: var(--fg2-theme-danger, #ff8c94); background: var(--fg2-theme-danger-bg, #2a1419); }
.effect.good { border-color: var(--fg2-theme-ok-line, #246c53); color: var(--fg2-theme-ok, #71ddb2); background: var(--fg2-theme-ok-bg, #0c2a21); }
</style>
