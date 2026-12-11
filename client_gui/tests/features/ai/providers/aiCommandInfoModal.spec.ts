import { describe, expect, it } from 'vitest'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import AiCommandInfoModal from '@/features/ai/providers/AiCommandInfoModal.vue'
import type { ProviderItem } from '@/features/ai/types'

const provider: ProviderItem = {
  id: 'cli-1', name: 'Claude', kind: 'claude', exec_type: 'cli', enabled: true, cli_command: '',
}

async function mountModal(item: ProviderItem = provider) {
  return mountApp(AiCommandInfoModal, { props: { provider: item } })
}

async function clickCopy() {
  const button = document.querySelector('.code-copy') as HTMLButtonElement
  button.focus()
  button.click()
  await settle()
}

describe('AiCommandInfoModal', () => {
  it('shows and copies the displayed default command when cli_command is empty', async () => {
    const clipboard = clipboardFake()
    const { wrapper } = await mountModal()
    expect(document.querySelector('.info-v')?.textContent).toBe('(기본 커맨드)')
    expect(document.querySelector('.code-copy')).not.toBeNull()
    await clickCopy()
    expect(clipboard.writes).toEqual(['(기본 커맨드)'])
    expect(wrapper.emitted('toast')?.[0]).toEqual(['커맨드를 클립보드에 복사했습니다.', 'success'])
    expect(document.querySelector('.code-copy')?.classList.contains('is-copied')).toBe(true)
  })

  it('offers a selected, focusable manual copy field after both paths fail', async () => {
    // The Clipboard write is refused, and the legacy copy command cannot succeed here either.
    clipboardFake().rejectNext()
    const { wrapper } = await mountModal({ ...provider, cli_command: 'claude run' })
    await clickCopy()
    const area = document.querySelector('.manual-copy') as HTMLTextAreaElement
    expect(area).toBeTruthy()
    expect(area.readOnly).toBe(true)
    expect(area.value).toBe('claude run')
    expect(document.activeElement).toBe(area)
    expect(area.selectionStart).toBe(0)
    expect(area.selectionEnd).toBe(area.value.length)
    expect(wrapper.emitted('toast')?.[0]?.[1]).toBe('danger')
    expect(document.querySelector('.code-copy')?.classList.contains('is-copied')).toBe(false)
  })
})
