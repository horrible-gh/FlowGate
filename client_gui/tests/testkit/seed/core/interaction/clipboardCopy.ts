// Stand-ins for the two copy routes of copyToClipboard: a Clipboard API that is missing or refuses, and document.execCommand.
import { onTestFinished, vi } from 'vitest'

export interface UnavailableClipboard {
  /** The texts the page tried to write through the Clipboard API, oldest first (all of them were refused). */
  attempts: string[]
}

/** `navigator.clipboard` is absent (`missing`) or rejects every write (`denied`). Put back after the test. */
export function clipboardUnavailable(mode: 'missing' | 'denied'): UnavailableClipboard {
  const attempts: string[] = []
  const clipboard = mode === 'missing'
    ? undefined
    : {
        writeText: (value: string) => {
          attempts.push(value)
          return Promise.reject(new DOMException('Clipboard access denied', 'NotAllowedError'))
        },
      }
  // A proxy rather than a copy: jsdom getters such as navigator.language need the real navigator as `this`.
  vi.stubGlobal('navigator', new Proxy(navigator, {
    get(object, key) {
      if (key === 'clipboard') return clipboard
      const member = Reflect.get(object, key, object)
      return typeof member === 'function' ? member.bind(object) : member
    },
    has: (object, key) => key === 'clipboard' || Reflect.has(object, key),
  }))
  return { attempts }
}

export interface CopyAttempt {
  /** Where the focused text area sat when the command ran. */
  parent: Element | null
  value: string
  selectionStart: number | null
  selectionEnd: number | null
}

export interface ExecCommandFake {
  /** Every command given to `document.execCommand`, oldest first. */
  commands: string[]
  /** What the focused text area held at each command. */
  copies: CopyAttempt[]
}

/**
 * `document.execCommand` for the legacy copy: it records the command and the focused text area, then answers `outcome`
 * (`true` or `false`), or throws it when it is an Error. Put back after the test.
 */
export function execCommandFake(outcome: boolean | Error = true): ExecCommandFake {
  const fake: ExecCommandFake = { commands: [], copies: [] }
  const original = Object.getOwnPropertyDescriptor(document, 'execCommand')
  Object.defineProperty(document, 'execCommand', {
    configurable: true,
    writable: true,
    value: (command: string) => {
      fake.commands.push(command)
      const area = document.activeElement as HTMLTextAreaElement | null
      fake.copies.push({
        parent: area?.parentElement ?? null,
        value: area?.value ?? '',
        selectionStart: area?.selectionStart ?? null,
        selectionEnd: area?.selectionEnd ?? null,
      })
      if (outcome instanceof Error) throw outcome
      return outcome
    },
  })
  onTestFinished(() => {
    if (original) Object.defineProperty(document, 'execCommand', original)
    else Reflect.deleteProperty(document, 'execCommand')
  })
  return fake
}
