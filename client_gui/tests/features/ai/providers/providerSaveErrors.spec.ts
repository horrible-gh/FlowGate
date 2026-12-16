import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import * as api from '@/features/ai/api'
import type { ProviderItem } from '@/features/ai/types'
import { signedIn } from '@testkit/network/signedIn'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'

registerAppMessages(i18n)

const cli = (id: string): ProviderItem => ({ id, name: id, exec_type: 'cli', kind: 'custom', enabled: true, cli_command: 'fake-cli' })
const apiItem: ProviderItem = { id: 'api', name: 'API', exec_type: 'api', kind: 'custom', enabled: true, api_model: 'fake-model', api_base_url: 'https://fake.test/v1', api_key_set: true }

describe('provider save error presentation', () => {
  beforeEach(() => {
    i18n.global.locale.value = 'ko'
  })

  it.each(['ko', 'en', 'ja'] as const)('shows row, name, field and reason in %s', async (locale) => {
    i18n.global.locale.value = locale
    apiFake.on('PUT /api/v1/system/ai-settings', httpError(422, { detail: { code: 'validation_failed', errors: [
      { index: 1, field: 'api_model', reason: 'too_long' }, { index: 0, field: 'cli_command', reason: 'required_for_cli' },
    ] } }))
    const error = await api.saveSystemAi([cli('one'), apiItem], 'one').catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(api.AiRequestError)
    const failure = error as api.AiRequestError
    expect(failure.fieldErrors).toHaveLength(2)
    expect(failure.message).toContain('API')
    expect(failure.message).toContain('one')
    expect(failure.message).toContain('200')
    expect(failure.message).toContain('2')
    expect(failure.message).not.toContain('settings.ai.')
  })
  it.each([
    [409, 'provider_in_use', 'common.toast.ai_provider_in_use'],
    [403, null, 'error.forbidden'],
    [401, null, 'error.unauthorized'],
  ] as const)('distinguishes HTTP %i / %s', async (status, code, key) => {
    if (status === 401) {
      signedIn({ refreshToken: 'provider-refresh' })
      apiFake.on('POST /auth/refresh', apiFake.ok({ access_token: 'provider-refreshed', refresh_token: 'provider-refresh-next' }))
    }
    const route = apiFake.on('PUT /api/v1/me/ai-providers', httpError(status, { detail: code ? { code } : 'denied' }))
    await expect(api.saveMyAi([])).rejects.toThrow(String(i18n.global.t(key)))
    expect(route.requests).toHaveLength(status === 401 ? 2 : 1)
  })
  it('distinguishes a network failure', async () => {
    const clock = fakeClock()
    apiFake.on('PUT /api/v1/system/ai-settings', networkError())
    await expect(api.saveSystemAi([], null)).rejects.toThrow(String(i18n.global.t('error.network')))
    await restoreConnection(clock)
  })
})
