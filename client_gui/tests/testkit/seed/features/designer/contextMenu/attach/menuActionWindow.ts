// Readers and drivers for the confirmation windows that the Designer menu commands open (title, input, submit, files).
import { settle } from '@testkit/time/settle'
import { item } from '@testkit/seed/features/designer/contextMenu/menuDom'

export const dialog = () => document.querySelector<HTMLElement>('[data-test^="dma-"][data-kind]')
export const q = <T extends HTMLElement = HTMLElement>(test: string) => document.querySelector<T>(`[data-test="${test}"]`)
export const submitButton = () => q<HTMLButtonElement>('dma-submit')!

/** Type a value into one of the window's fields. */
export function type(test: string, value: string): void {
  const field = q<HTMLInputElement | HTMLTextAreaElement>(test)!
  field.value = value
  field.dispatchEvent(new Event('input', { bubbles: true }))
}

/** Click a menu item and wait for the window it opens. */
export async function choose(key: string, level = 0): Promise<void> {
  item(key, level).click()
  await settle(3)
}

/** Give the upload window's file input the named files, as a person picking them would. */
export function pick(names: readonly string[]): void {
  const input = q<HTMLInputElement>('dma-files')!
  Object.defineProperty(input, 'files', { configurable: true, value: names.map((name) => new File([name], name)) })
  input.dispatchEvent(new Event('change'))
}

/** Tick the upload window's overwrite confirmation. */
export async function confirmOverwrite(): Promise<void> {
  const overwrite = q<HTMLInputElement>('dma-overwrite')!
  overwrite.checked = true
  overwrite.dispatchEvent(new Event('change'))
  await settle(3)
}
