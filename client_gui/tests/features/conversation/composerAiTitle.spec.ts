// settings AI tab: title AI without auto (F96-13): the title AI offers 답한 AI 그대로, 끄기 and the chat AIs, never 자동.
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'

beforeEach(() => {
  serveAiPrefs()
})

async function openAiTab(stored: string): Promise<VueWrapper> {
  serveAiPrefs({ title_provider: stored, title_provider_effective: 'executor' })
  const w = await mountSettings()
  await w.get('[data-test="conv-settings-btn"]').trigger('click')
  await w.findAll('[role="tab"]')[2].trigger('click')
  await settle(3)
  return w
}
const options = (w: VueWrapper) => w.findAll('[data-test="conv-setting-title-ai"] option')
const selected = (w: VueWrapper) => (w.get('[data-test="conv-setting-title-ai"]').element as HTMLSelectElement).value

describe('settings AI tab: title AI without auto (F96-13)', () => {
  it('offers the answering-AI option (first, the default), off, a separator and the chat AI, no auto', async () => {
    const w = await openAiTab('executor')
    expect(options(w).map((o) => o.text())).toEqual(['답한 AI 그대로', '끄기', '──────────', 'Claude Haiku 5.5 (AG)', 'Codex GPT 6.1 Sol(AG)'])
    expect(options(w).map((o) => o.attributes('value'))).not.toContain('auto')
    expect(w.get('[data-test="conv-setting-title-ai"]').text()).not.toContain('자동')
    expect(selected(w)).toBe('executor')
  })

  it('shows a stored auto value as the answering-AI option and saves nothing for it', async () => {
    const w = await openAiTab('auto')
    expect(selected(w)).toBe('executor')
    expect(options(w).map((o) => o.attributes('value'))).not.toContain('auto')
    expect(apiFake.requests.filter((r) => r.method === 'PATCH')).toHaveLength(0)
  })
})
