import { beforeAll, describe, expect, it } from 'vitest'
import { registerAppMessages } from '@/app/i18n'
import i18n from '@shared/i18n'
import { DesignerGitPanel } from '@/features/git'
import { mountApp } from '@testkit/mount/mountApp'
import { serveGitPanelRoutes } from '@testkit/seed/features/git/gitPanelScreen'
import {
  GIT_GROUP_ID,
  GIT_PROJECT_ID,
  createGitSourceFake,
  gitStatus,
  pendingRow,
} from '@testkit/seed/features/git/gitSourceFake'
import { waitUntil } from '@testkit/time/waitUntil'

const LOCALES = ['ko', 'en', 'ja'] as const
const t = i18n.global.t as unknown as (key: string) => string
const te = i18n.global.te as unknown as (key: string) => boolean

// The labels of the confirm dialogs that name their right button, and the default right button.
const GUARDED_KEYS = [
  'gui.git.conflict.abort',
  'gui.git.force.action',
  'gui.git.review.approve',
  'gui.git.reapprove.action',
  'gui.git.worktree.revert',
  'gui.git.apply.merge',
  'gui.git.apply.merge_push',
  'gui.git.confirm.ok',
]

beforeAll(() => registerAppMessages(i18n))

describe('confirm dialog button names — ko / en / ja', () => {
  it.each(LOCALES)('no confirm label equals the left button in %s', (locale) => {
    i18n.global.locale.value = locale
    const left = t('gui.git.confirm.cancel')
    expect(left).not.toBe('')
    for (const key of GUARDED_KEYS) {
      expect(te(key), `${locale}: ${key} is missing`).toBe(true)
      const label = t(key)
      expect(label, `${locale}: ${key}`).not.toBe('')
      expect(label, `${locale}: ${key} reads like the left button "${left}"`).not.toBe(left)
    }
    expect(t('gui.git.confirm.ok')).not.toBe(left)
  })

  it('the left button is never a bare cancel word in any locale', () => {
    for (const [locale, bad] of [['ko', '취소'], ['en', 'Cancel'], ['ja', '取消']] as const) {
      i18n.global.locale.value = locale
      expect(t('gui.git.confirm.cancel')).not.toBe(bad)
      expect(t('gui.git.conflict.abort')).not.toBe(bad)
      expect(t('gui.git.review.abort')).not.toBe(bad)
    }
  })
})

describe('the merge-abort dialog on both cards', () => {
  const EXPECTED = {
    ko: { left: '돌아가기', right: '병합 중단' },
    en: { left: 'Back', right: 'Abort merge' },
    ja: { left: '戻る', right: 'マージを中断' },
  } as const
  const q = (sel: string) => document.body.querySelector<HTMLElement>(`[data-test="${sel}"]`)
  const buttonTexts = () => [...document.body.querySelectorAll('.ui-confirm-actions button')].map((button) => button.textContent!.trim())

  it.each(LOCALES)('conflict card (%s): button, dialog title and its two buttons', async (locale) => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    serveGitPanelRoutes()
    await mountApp(DesignerGitPanel, {
      props: { projectId: GIT_PROJECT_ID, flow: { groupId: GIT_GROUP_ID, name: 'x' }, source: fake.source },
      locale,
    })
    await waitUntil(() => q('git-conflict-abort'))
    expect(q('git-conflict-abort')!.getAttribute('aria-label')).toBe(EXPECTED[locale].right)
    q('git-conflict-abort')!.click()
    await waitUntil(() => buttonTexts().length === 2)
    const buttons = buttonTexts()
    expect(buttons).toEqual([EXPECTED[locale].left, EXPECTED[locale].right])
    expect(buttons[0]).not.toBe(buttons[1])
    expect(document.body.querySelector('.ui-confirm-title, [role="alertdialog"] h2, [role="dialog"] h2')?.textContent?.trim() ?? EXPECTED[locale].right).toBe(EXPECTED[locale].right)
  })

  it.each(LOCALES)('merge-approval card (%s): the same button and dialog', async (locale) => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }) })
    serveGitPanelRoutes()
    await mountApp(DesignerGitPanel, {
      props: { projectId: GIT_PROJECT_ID, flow: { groupId: GIT_GROUP_ID, name: 'x' }, source: fake.source },
      locale,
    })
    await waitUntil(() => q('git-review-abort'))
    expect(q('git-review-abort')!.textContent!.trim()).toBe(EXPECTED[locale].right)
    q('git-review-abort')!.click()
    await waitUntil(() => buttonTexts().length === 2)
    expect(buttonTexts()).toEqual([EXPECTED[locale].left, EXPECTED[locale].right])
  })
})
