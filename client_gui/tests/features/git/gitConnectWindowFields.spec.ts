import { describe, expect, it } from 'vitest'
import type { GitConnectForm } from '@/features/git/types'
import GitConnectWindow from '@/features/git/GitConnectWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { choose, click, q, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { settle } from '@testkit/time/settle'

// A made-up token: it is typed, and the specs check where it can end up.
const TYPED = 'typed-token-value'

async function mountWindow(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(GitConnectWindow, { props: { open: true, ...props } })
  await settle()
  return wrapper
}

async function fill() {
  await typeInto('git-connect-remote', '  https://github.com/org/repo.git ')
  await choose('git-connect-provider', 'github')
  await typeInto('git-connect-username', 'dev')
  await typeInto('git-connect-secret', TYPED)
  await typeInto('git-connect-branch', ' v0.2 ')
}

describe('the connect window layout', () => {
  it('shows the five fields in order with the mockup words', async () => {
    await mountWindow()
    const labels = [...document.body.querySelectorAll('.gxc-row label')].map((el) => el.textContent?.trim())
    expect(labels).toEqual(['저장소 URL', '제공자', '사용자명', '인증 토큰', 'Base branch'])
    expect(q<HTMLInputElement>('git-connect-remote')?.placeholder).toBe('https://github.com/org/repo.git')
    const options = [...(q<HTMLSelectElement>('git-connect-provider')?.options ?? [])].map((o) => [o.value, o.textContent?.trim()])
    expect(options).toEqual([
      ['generic', 'Generic Git'],
      ['github', 'GitHub'],
      ['gitlab', 'GitLab'],
      ['gitea', 'Gitea'],
      ['gitbucket', 'GitBucket'],
    ])
    expect(q<HTMLSelectElement>('git-connect-provider')?.value).toBe('generic')
    expect(q<HTMLInputElement>('git-connect-branch')?.value).toBe('main')
    expect(text('git-connect-title')).toBe('⑂ Git 연결')
  })

  it('labels point at their inputs', async () => {
    await mountWindow()
    for (const label of document.body.querySelectorAll<HTMLLabelElement>('.gxc-row label')) {
      expect(document.getElementById(label.htmlFor), label.textContent ?? '').not.toBeNull()
    }
  })

  it('the token field is a password field the browser does not fill', async () => {
    await mountWindow()
    const secret = q<HTMLInputElement>('git-connect-secret')
    expect(secret?.type).toBe('password')
    expect(secret?.getAttribute('autocomplete')).toBe('new-password')
    expect(secret?.placeholder).toBe('')
  })

  it('a stored token is only mentioned in the placeholder', async () => {
    await mountWindow({ hasStoredSecret: true })
    const secret = q<HTMLInputElement>('git-connect-secret')
    expect(secret?.placeholder).toBe('저장된 토큰 사용 · 바꿀 때만 입력')
    expect(secret?.value).toBe('')
  })

  it('the footer has the test button on the left with its status, then cancel and connect', async () => {
    await mountWindow()
    const buttons = [...document.body.querySelectorAll('.gxc-footer button')].map((el) => el.textContent?.trim())
    expect(buttons).toEqual(['연결 테스트', '취소', '연결'])
    expect(q('git-connect-test')?.parentElement?.classList.contains('gxc-footer-test')).toBe(true)
    expect(q('git-connect-submit')?.classList.contains('primary')).toBe(true)
    expect(q('git-connect-message')?.getAttribute('aria-live')).toBe('polite')
    expect(text('git-connect-message')).toBe('')
    expect(q('git-connect-message')?.classList.contains('is-empty')).toBe(true)
  })

  it('opens with the values it is given, never with a token', async () => {
    await mountWindow({ initial: { repoUrl: 'git@host:org/r.git', provider: 'gitea', username: 'me', baseBranch: 'dev' } })
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe('git@host:org/r.git')
    expect(q<HTMLSelectElement>('git-connect-provider')?.value).toBe('gitea')
    expect(q<HTMLInputElement>('git-connect-username')?.value).toBe('me')
    expect(q<HTMLInputElement>('git-connect-branch')?.value).toBe('dev')
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
  })

  it('renders nothing while closed', async () => {
    await mountWindow({ open: false })
    expect(q('git-connect-window')).toBeNull()
  })
})

describe('the connect window input check', () => {
  it('an empty URL shows the mockup line, and neither test nor connect is sent', async () => {
    const w = await mountWindow()
    await click('git-connect-test')
    expect(text('git-connect-message')).toBe('저장소 URL과 Base branch를 입력하세요.')
    await click('git-connect-submit')
    expect(w.emitted('test')).toBeUndefined()
    expect(w.emitted('connect')).toBeUndefined()
  })

  it('an empty Base branch shows the same line', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-remote', 'https://github.com/org/repo.git')
    await typeInto('git-connect-branch', '  ')
    await click('git-connect-submit')
    expect(text('git-connect-message')).toBe('저장소 URL과 Base branch를 입력하세요.')
    expect(w.emitted('connect')).toBeUndefined()
  })

  it('a URL that is not http(s), ssh or user@host reads as a format error', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-remote', 'github.com/org/repo')
    await click('git-connect-test')
    expect(text('git-connect-message')).toBe('저장소 URL 형식을 확인하세요.')
    expect(w.emitted('test')).toBeUndefined()
  })

  it('accepts ssh:// and the scp-like form', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-remote', 'ssh://git@host/org/repo.git')
    await click('git-connect-test')
    await typeInto('git-connect-remote', 'git@github.com:org/repo.git')
    await click('git-connect-test')
    expect(w.emitted('test')).toHaveLength(2)
    expect(text('git-connect-message')).toBe('')
  })

  it('typing clears the line and reports input-change', async () => {
    const w = await mountWindow()
    await click('git-connect-test')
    expect(text('git-connect-message')).not.toBe('')
    await typeInto('git-connect-remote', 'h')
    expect(text('git-connect-message')).toBe('')
    expect(w.emitted('input-change')).toBeTruthy()
  })
})

describe('the connect window test and connect payloads', () => {
  it('a valid form goes up trimmed with test and with connect', async () => {
    const w = await mountWindow()
    await fill()
    await click('git-connect-test')
    await click('git-connect-submit')
    const expected: GitConnectForm = {
      repoUrl: 'https://github.com/org/repo.git',
      provider: 'github',
      username: 'dev',
      secret: TYPED,
      baseBranch: 'v0.2',
    }
    expect(w.emitted('test')).toEqual([[expected]])
    expect(w.emitted('connect')).toEqual([[expected]])
  })

  it('shows the outcome it is given beside the test button and in the message area', async () => {
    const w = await mountWindow()
    await w.setProps({ testState: { ok: true, messageKey: 'gui.git.connect.test' } })
    expect(text('git-connect-test-status')).toBe('연결 테스트')
    expect(q('git-connect-test-status')?.classList.contains('is-success')).toBe(true)
    await w.setProps({ testState: { ok: false, messageKey: 'gui.git.connect.invalid_url' } })
    expect(q('git-connect-test-status')?.classList.contains('is-error')).toBe(true)
    await w.setProps({ message: { tone: 'info', messageKey: 'gui.git.connect.required' } })
    expect(text('git-connect-message')).toBe('저장소 URL과 Base branch를 입력하세요.')
    expect(q('git-connect-message')?.classList.contains('is-info')).toBe(true)
  })

  it('says nothing on its own after a valid test: no success without an answer', async () => {
    await mountWindow()
    await fill()
    await click('git-connect-test')
    expect(text('git-connect-test-status')).toBe('')
    expect(text('git-connect-message')).toBe('')
  })

  it('busy: fields and buttons are off, and the running button says so', async () => {
    const w = await mountWindow({ busy: 'testing' })
    expect(text('git-connect-test')).toBe('테스트 중…')
    for (const id of ['git-connect-remote', 'git-connect-provider', 'git-connect-username', 'git-connect-secret', 'git-connect-branch']) {
      expect((q(id) as HTMLInputElement).disabled, id).toBe(true)
    }
    for (const id of ['git-connect-test', 'git-connect-cancel', 'git-connect-submit']) {
      expect((q(id) as HTMLButtonElement).disabled, id).toBe(true)
    }
    await w.setProps({ busy: 'connecting' })
    expect(text('git-connect-submit')).toBe('연결 중…')
    expect(text('git-connect-test')).toBe('연결 테스트')
  })

  it('readOnly: test and connect are off, cancel stays', async () => {
    await mountWindow({ readOnly: true })
    expect((q('git-connect-test') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-connect-submit') as HTMLButtonElement).disabled).toBe(true)
    expect((q('git-connect-cancel') as HTMLButtonElement).disabled).toBe(false)
  })
})
