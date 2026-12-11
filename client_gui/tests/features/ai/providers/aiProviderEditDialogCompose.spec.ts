import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import AiProviderEditDialog from '@/features/ai/providers/AiProviderEditDialog.vue'
import type { ProviderItem } from '@/features/ai/types'
import { mountApp } from '@testkit/mount/mountApp'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const CLAUDE = 'claude --model claude-opus-5-5 --effort high --dangerously-skip-permissions -p -'
const CODEX_61 = 'codex --ask-for-approval never --sandbox danger-full-access exec --skip-git-repo-check --json --model gpt-6.1-sol -c model_reasoning_effort=high -'

let clock: FakeClock
let answers: ReturnType<typeof cliPresetAnswers>

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector(selector) as T | null
const select = (id: string) => $<HTMLSelectElement>(`#${id}`)!
const field = (id: string) => select(id).closest('.form-group') as HTMLElement
const save = () => $<HTMLButtonElement>('.dialog-actions .ui-btn--primary')!
const nameInput = () => $<HTMLInputElement>('#provider-name')!
const command = () => $<HTMLTextAreaElement>('#provider-command')
// The Edit manually button sits next to the command preview and opens the command editor.
const commandSwitch = () => $<HTMLButtonElement>('.command-edit-btn')!
const preview = () => $('.command-preview')
const link = (text: string) => Array.from(document.querySelectorAll<HTMLButtonElement>('.link-btn')).find((b) => b.textContent?.trim() === text)

async function choose(id: string, value: string) {
  select(id).value = value
  const input = select(id).tagName === 'INPUT'
  select(id).dispatchEvent(new Event(input ? 'input' : 'change'))
  if (input) await clock.advance(350)
  await settle()
}
async function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  el.value = value
  el.dispatchEvent(new Event('input'))
  await settle()
}

async function open(provider: ProviderItem | null) {
  const { wrapper } = await mountApp(AiProviderEditDialog, { props: { open: true, provider } })
  await settle()
  return wrapper
}
const saved = (w: VueWrapper) => {
  const calls = (w.emitted('save') ?? []) as [ProviderItem][]
  return calls[calls.length - 1]?.[0]
}

beforeEach(() => {
  clock = fakeClock()
  answers = cliPresetAnswers()
})

describe('composition', () => {
  it('debounces new version/model input for 300ms and saves the latest command', async () => {
    const w = await open(null)
    const base = answers.compose.requests.length
    await type($<HTMLInputElement>('#provider-version')!, '5.6')
    await clock.advance(299)
    await settle()
    expect(answers.compose.requests).toHaveLength(base)
    expect(save().disabled).toBe(true)
    await type($<HTMLInputElement>('#provider-model-name')!, 'nova')
    await clock.advance(299)
    await settle()
    expect(answers.compose.requests).toHaveLength(base)
    await clock.advance(1)
    await settle()
    expect(answers.compose.requests).toHaveLength(base + 1)
    expect(answers.compose.requests[base]!.body).toMatchObject({ version: '5.6', model: 'nova' })
    save().click()
    expect(saved(w)!.cli_command).toContain('claude-nova-5-6')
  })

  it('opens a new AI with the composed command on the preview line, which stays while Manual edit is open', async () => {
    await open(null)
    expect(nameInput().value).toBe('Claude Opus 5.5')
    expect(command()).toBeNull()
    expect(preview()!.textContent?.trim()).toBe(CLAUDE)
    expect(preview()!.getAttribute('title')).toBe(CLAUDE)
    expect(commandSwitch().textContent?.trim()).toBe('직접 편집')
    expect(commandSwitch().getAttribute('aria-expanded')).toBe('false')
    commandSwitch().click()
    await settle()
    expect(command()!.value).toBe(CLAUDE)
    expect($<HTMLInputElement>('#provider-executable')!.value).toBe('claude')
    // The preview line is always shown; the editor opens below it.
    expect(preview()!.textContent?.trim()).toBe(CLAUDE)
    expect(preview()!.compareDocumentPosition(command()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(commandSwitch().textContent?.trim()).toBe('편집 닫기')
    expect(commandSwitch().getAttribute('aria-expanded')).toBe('true')
    await type(command()!, `${CLAUDE} --verbose`)
    expect(preview()!.textContent?.trim()).toBe(`${CLAUDE} --verbose`)
    expect(preview()!.getAttribute('title')).toBe(`${CLAUDE} --verbose`)
    commandSwitch().click()
    await settle()
    expect(command()).toBeNull()
    expect(preview()!.textContent?.trim()).toBe(`${CLAUDE} --verbose`)
  })

  it('recomposes name and command after typed selection settles', async () => {
    await open(null)
    commandSwitch().click()
    await settle()
    await choose('provider-kind', 'codex')
    await choose('provider-version', '6.1')
    expect(nameInput().value).toBe('Codex GPT-6.1 Sol')
    expect(command()!.value).toBe(CODEX_61)
    await choose('provider-kind', 'gemini')
    expect(nameInput().value).toBe('Gemini 3.8 Flash')
    expect(command()!.value).toContain('agy --output-format stream-json')
  })

  it('stops only the name when the name is edited, and "Use automatic name" brings it back', async () => {
    await open(null)
    commandSwitch().click()
    await settle()
    expect(link('자동 이름으로')).toBeUndefined()
    await type(nameInput(), 'Claude Opus 5.5 (AG)')
    await choose('provider-model-name', 'sonnet')
    expect(nameInput().value).toBe('Claude Opus 5.5 (AG)')
    expect(command()!.value).toContain('claude-sonnet-5-5')
    link('자동 이름으로')!.click()
    await settle()
    expect(nameInput().value).toBe('Claude Sonnet 5.5')
    expect(link('자동 이름으로')).toBeUndefined()
  })

  it('stops only the command when the command is edited', async () => {
    await open(null)
    commandSwitch().click()
    await settle()
    await type(command()!, `${CLAUDE} --verbose`)
    expect($('.command-chip')!.textContent?.trim()).toBe('직접 편집')
    await choose('provider-model-name', 'haiku')
    expect(nameInput().value).toBe('Claude Haiku 5.5')
    expect(command()!.value).toBe(`${CLAUDE} --verbose`)
    link('조합값으로 되돌리기')!.click()
    await settle()
    expect(command()!.value).toContain('claude-haiku-5-5')
    expect($('.command-chip')!.textContent?.trim()).toBe('조합값')
  })

  it('puts the executable at the front of the command and refuses one with a shell operator', async () => {
    await open(null)
    commandSwitch().click()
    await settle()
    await type($<HTMLInputElement>('#provider-executable')!, '/home/agent/tools/claude-linux/claude-account1')
    await clock.advance(350)
    await settle()
    expect(command()!.value.startsWith('/home/agent/tools/claude-linux/claude-account1 --model')).toBe(true)
    await type($<HTMLInputElement>('#provider-executable')!, 'claude|cat')
    await clock.advance(350)
    await settle()
    // The executable and format refusals arrive with the same look, so the executable branch is proven by the
    // field itself: only an invalid executable marks #provider-executable invalid.
    const executable = $<HTMLInputElement>('#provider-executable')!
    expect(executable.getAttribute('aria-invalid')).toBe('true')
    expect(executable.classList.contains('is-invalid')).toBe(true)
    // The Format error sits right under the wrong field, not in the top .form-error.
    const error = $('#provider-executable-error')!
    expect(error.textContent?.trim()).toBe('형식 오류')
    expect(field('provider-executable').contains(error)).toBe(true)
    expect(executable.getAttribute('aria-describedby')).toBe('provider-executable-error')
    expect($('.form-error')?.textContent ?? '').not.toContain('형식 오류')
    expect(save().disabled).toBe(true)
  })

  it('shows Invalid format right under Reasoning effort for a malformed value, not in the top error, and clears it once fixed', async () => {
    await open(null)
    await choose('provider-effort', 'high;echo')
    const error = $('#provider-effort-error')!
    expect(error.textContent?.trim()).toBe('형식 오류')
    expect(field('provider-effort').contains(error)).toBe(true)
    expect($('.form-error')?.textContent ?? '').not.toContain('형식 오류')
    expect(save().disabled).toBe(true)
    await choose('provider-effort', 'high')
    expect($('#provider-effort-error')).toBeNull()
  })

  it('without Manual edit there is only the preview line, which follows the selection', async () => {
    await open(null)
    expect(command()).toBeNull()
    expect($('#provider-executable')).toBeNull()
    await choose('provider-model-name', 'haiku')
    expect(preview()!.textContent).toContain('claude-haiku-5-5')
  })

  it('Custom drops version/model/effort and shows the command editor under the preview line', async () => {
    await open(null)
    await choose('provider-kind', 'custom')
    expect($('.model-row')).toBeNull()
    expect($('#provider-version')).toBeNull()
    expect($('#provider-model-name')).toBeNull()
    expect($('#provider-effort')).toBeNull()
    expect($('#provider-executable')).toBeNull()
    expect(command()).not.toBeNull()
    // The preview line stays even though the editor is always open here.
    expect(preview()!.textContent?.trim()).toBe((command()!.value || '—').trim())
    await type(command()!, 'my-cli --flag')
    expect(preview()!.textContent?.trim()).toBe('my-cli --flag')
    expect($('.command-edit-btn')).toBeNull()
    expect($('.command-chip')!.textContent?.trim()).toBe('직접 입력')
  })
})
