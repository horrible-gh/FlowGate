import { describe, expect, it } from 'vitest'
import { GitSettingsButton } from '@/features/git'
import { mountApp } from '@testkit/mount/mountApp'
import { callsOf, click, GIT_URL, offlineSource, PROJECT, q, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { settle } from '@testkit/time/settle'

// The `Git settings` button of the project settings and the Git station: the connection window without the Git tab.

async function mountButton(props: Record<string, unknown> = {}) {
  const fake = offlineSource()
  const { wrapper } = await mountApp(GitSettingsButton, { props: { projectId: PROJECT, source: fake.source, 'data-test': 'open', ...props } })
  await settle()
  return { wrapper, fake }
}

describe('GitSettingsButton', () => {
  it('opens the connection window, saves for its project and tells of the change', async () => {
    const { wrapper, fake } = await mountButton()
    expect(text('open')).toBe('Git 설정')
    expect(q('git-connect-window')).toBeNull()
    await click('open')
    await typeInto('git-connect-remote', GIT_URL)
    await click('git-connect-submit', 3)
    expect(callsOf(fake, 'saveGitConfig')).toEqual([[PROJECT, expect.objectContaining({ repoUrl: GIT_URL })]])
    expect(q('git-connect-window')).toBeNull()
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('is off without the permission or a project', async () => {
    const { wrapper } = await mountButton({ readOnly: true })
    expect(q<HTMLButtonElement>('open')?.disabled).toBe(true)
    await wrapper.setProps({ readOnly: false, projectId: null })
    expect(q<HTMLButtonElement>('open')?.disabled).toBe(true)
  })

  it('closes its window when the project changes', async () => {
    const { wrapper } = await mountButton()
    await click('open')
    expect(q('git-connect-window')).not.toBeNull()
    await wrapper.setProps({ projectId: 'other' })
    await settle()
    expect(q('git-connect-window')).toBeNull()
  })
})
