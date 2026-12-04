<!-- @third-party Feather; user icon: https://github.com/feathericons/feather; MIT. Full text: third_party/licenses/feather-LICENSE.txt at repository root. -->
<template>
  <div class="fg-login-step">
    <h1 id="fg-login-title" class="fg-login-title">{{ t('auth.login.title') }}</h1>
    <!-- OS sign-in: the same two fields go to /auth/os-login; this line says which sign-in is used. -->
    <div v-if="isOs" class="fg-login-mode" data-testid="os-login-mode">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="15" rx="2" /><path d="M8 22h8m-4-4v4" /></svg>
      <div>
        <strong>{{ t('auth.login.os_mode') }}</strong>
        <span>{{ t('auth.login.os_mode_hint') }}</span>
      </div>
    </div>
    <form class="fg-login-form" novalidate @submit.prevent="handleSubmit">
      <div class="fg-login-field-group">
        <label class="fg-login-label" for="fg-login-username">
          {{ isOs ? t('auth.login.os_username') : t('auth.login.username_or_email') }}<span class="fg-login-required">*</span>
        </label>
        <div class="fg-login-field">
          <svg class="fg-login-field-icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" /><circle cx="12" cy="7" r="4" /></svg>
          <input
            id="fg-login-username"
            ref="usernameInput"
            v-model.trim="username"
            name="username"
            type="text"
            autocomplete="username"
            spellcheck="false"
            :placeholder="isOs ? t('auth.login.os_username_placeholder') : t('auth.login.username_or_email_placeholder')"
            :disabled="loading"
          />
        </div>
      </div>

      <div class="fg-login-field-group fg-login-field-group--password">
        <label class="fg-login-label" for="fg-login-password">
          {{ t('auth.login.password') }}<span class="fg-login-required">*</span>
        </label>
        <div class="fg-login-field">
          <svg class="fg-login-field-icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="10" width="16" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" /></svg>
          <input
            id="fg-login-password"
            v-model="password"
            name="password"
            :type="showPassword ? 'text' : 'password'"
            autocomplete="current-password"
            :placeholder="t('auth.login.password_placeholder')"
            :disabled="loading"
          />
          <button
            type="button"
            class="fg-login-password-toggle"
            data-testid="password-toggle"
            :aria-label="showPassword ? t('auth.login.hide_password') : t('auth.login.show_password')"
            :aria-pressed="showPassword ? 'true' : 'false'"
            @click="showPassword = !showPassword"
          >
            <svg v-if="showPassword" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3l18 18M10.6 6.1A11.8 11.8 0 0 1 12 6c6.5 0 10 6 10 6a13.2 13.2 0 0 1-3.2 3.7M6.2 6.3C3.5 8.1 2 12 2 12s3.5 6 10 6a10.7 10.7 0 0 0 4.2-.8" /><path d="M10 10a3 3 0 0 0 4 4" /></svg>
            <svg v-else width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></svg>
          </button>
        </div>
      </div>

      <button class="fg-login-primary" type="submit" :disabled="loading || osBlocked" data-testid="login-submit">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 17l5-5-5-5M15 12H3" /><path d="M12 3h6a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-6" /></svg>
        <span>{{ isOs ? t('auth.login.os_submit') : t('auth.login.submit') }}</span>
      </button>
    </form>

    <!-- v02test.0090: "OS 로그인" switches the form to OS sign-in. It is off (with the reason in one
         line) unless GET /auth/login-options answered os_login: true; while that read is out it is off
         without a reason. In OS sign-in the same place goes back to the FlowGate password sign-in. -->
    <button
      v-if="isOs"
      class="fg-login-secondary"
      type="button"
      data-testid="os-login-back"
      :disabled="loading"
      @click="switchMode('local')"
    >
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6" /></svg>
      <span>{{ t('auth.login.os_back') }}</span>
    </button>
    <template v-else>
      <button
        class="fg-login-secondary"
        type="button"
        data-testid="os-login"
        :disabled="loading || osAvailable !== true"
        :aria-describedby="osAvailable === false ? 'fg-login-os-unavailable' : undefined"
        @click="switchMode('os')"
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="15" rx="2" /><path d="M8 22h8m-4-4v4" /></svg>
        <span>{{ t('auth.login.os_login') }}</span>
      </button>
      <p v-if="osAvailable === false" id="fg-login-os-unavailable" class="fg-login-os-reason" data-testid="os-login-unavailable">
        {{ t('auth.login.os_unavailable') }}
      </p>
    </template>

    <p class="fg-login-help">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" /></svg>
      <span>{{ t('auth.login.forgot_password') }} {{ t('auth.login.contact_admin') }}</span>
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { LoginCredentials, LoginMode } from '../stores/auth'

const props = withDefaults(
  defineProps<{
    loading: boolean
    /** Which sign-in the fields are for. */
    mode?: LoginMode
    /** GET /auth/login-options: true = OS sign-in usable, false = not, null = still asking. */
    osAvailable?: boolean | null
  }>(),
  { mode: 'local', osAvailable: null },
)

const emit = defineEmits<{
  submit: [payload: LoginCredentials]
  invalid: [message: string]
  'switch-mode': [mode: LoginMode]
}>()

const { t } = useI18n()
const username = ref('')
const password = ref('')
const showPassword = ref(false)
const usernameInput = ref<HTMLInputElement | null>(null)
const isOs = computed(() => props.mode === 'os')
// The server answered 503 os_login_unavailable (or login-options said no): the OS form cannot be sent
// again; the error line stays and the os_back link (back to password sign-in) still goes back.
const osBlocked = computed(() => isOs.value && props.osAvailable === false)

// Switching sign-in keeps nothing typed for the other kind of account: both fields are cleared.
const switchMode = (mode: LoginMode) => {
  password.value = ''
  username.value = ''
  showPassword.value = false
  emit('switch-mode', mode)
  void nextTick(() => usernameInput.value?.focus({ preventScroll: true }))
}

const handleSubmit = () => {
  if (osBlocked.value) return
  if (!username.value || !password.value) {
    emit('invalid', t('auth.login.required'))
    return
  }
  emit('submit', {
    username: username.value,
    password: password.value,
    remember_me: false,
  })
}

onMounted(async () => {
  await nextTick()
  usernameInput.value?.focus({ preventScroll: true })
})
</script>
