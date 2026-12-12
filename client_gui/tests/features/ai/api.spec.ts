import { afterEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { AiRequestError, listAiGroups } from '@/features/ai/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'

// A failed AI request reports a localized sentence of its own: the server's words when it sent some, else the fallback of
// the operation in the language of the screen. The server's code follows the sentence when the catalog does not know it.

registerAppMessages(i18n)

const FALLBACK = {
  ja: 'AI グループを読み込めませんでした。',
  en: 'Could not load AI groups.',
} as const
const NETWORK = {
  ja: 'ネットワーク接続に失敗しました。',
  en: 'Network connection failed.',
} as const
const LOCALES = [['ja'], ['en']] as const

const setLocale = (locale: 'ko' | 'ja' | 'en') => {
  i18n.global.locale.value = locale
}

const failureOf = async (): Promise<AiRequestError> => {
  const error = await listAiGroups().catch((reason: unknown) => reason)
  expect(error).toBeInstanceOf(AiRequestError)
  return error as AiRequestError
}

describe('listAiGroups', () => {
  afterEach(() => setLocale('ko'))

  it('reads the groups from the server and gives none when the answer lists nothing', async () => {
    const group = { id: 'g', name: 'Group' }
    const route = apiFake.on('GET /api/v1/ai-groups', apiFake.ok({ items: [group] }), apiFake.ok({}))

    await expect(listAiGroups()).resolves.toEqual([group])
    await expect(listAiGroups()).resolves.toEqual([])

    expect(route.requests).toHaveLength(2)
  })

  it.each(LOCALES)('reports a dropped connection with the network sentence in %s', async (locale) => {
    setLocale(locale)
    const clock = fakeClock()
    fixedRandom(0)
    apiFake.on('GET /api/v1/ai-groups', networkError())

    const outcome = failureOf()
    // The read is sent again five times with growing waits before it is given up.
    await clock.advance(9_500)
    const error = await outcome

    expect(error.message).toBe(NETWORK[locale])
    expect(error.code).toBeNull()
    await restoreConnection(clock)
  })

  it.each(LOCALES)('reports the localized fallback and the code when the server sent a code without words in %s', async (locale) => {
    setLocale(locale)
    apiFake.on('GET /api/v1/ai-groups', httpError(500, { error: { code: 'brand_new_code' } }))

    const error = await failureOf()

    expect(error.message).toBe(`${FALLBACK[locale]} (brand_new_code)`)
    expect(error.code).toBe('brand_new_code')
  })

  it.each(LOCALES)('reports the localized fallback alone when the server sent an empty body in %s', async (locale) => {
    setLocale(locale)
    apiFake.on('GET /api/v1/ai-groups', httpError(500, {}))

    const error = await failureOf()

    expect(error.message).toBe(FALLBACK[locale])
    expect(error.code).toBeNull()
  })

  it.each(LOCALES)('keeps the words the server sent and adds its code in %s', async (locale) => {
    setLocale(locale)
    apiFake.on('GET /api/v1/ai-groups', httpError(409, { error: { code: 'brand_new_code', message: '서버가 보낸 설명' } }))

    const error = await failureOf()

    expect(error.message).toBe('서버가 보낸 설명 (brand_new_code)')
  })
})
