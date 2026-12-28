// pasted text kept as a file: when a paste becomes one, and what a chip shows of a text. One place, so the paste, the
// chip, the expand and the restored drafts read the same values. The size limit of one file is not here: only the
// server has it (media/text.py) and refuses a larger upload with 413.
import type { TurnText } from './types'

/** A paste longer than either of these becomes a file; typed text never does. */
export const LONG_TEXT_CHARS = 1000
export const LONG_TEXT_LINES = 20
/** The server's limit of a message body (a chip opened into the input must still fit). */
export const MAX_BODY_BYTES = 65_536
const HEAD_CHARS = 80

/** Line breaks as the input holds them. */
export const inputText = (text: string): string => text.replace(/\r\n?/g, '\n')

export const textBytes = (text: string): number => new TextEncoder().encode(text).length

/** The size the server checks against MAX_BODY_BYTES: it composes the letters (NFC) first, which can make a text longer. */
export const bodyBytes = (text: string): number => textBytes(inputText(text).normalize('NFC'))

/** A message text as the server stores it (turn.py `normalize_body`), to tell whether the input still holds a stored message. */
export const storedBody = (text: string): string =>
  inputText(text.normalize('NFC')).split('\n').map((line) => line.trimEnd()).join('\n').trim()

/**
 * What a chip shows: characters of the text as pasted (Unicode code points; a Windows line break is two), lines and the
 * first line with something in it.
 */
export function measureText(text: string): Pick<TurnText, 'chars' | 'lines' | 'head'> {
  let chars = 0
  for (let at = 0; at < text.length; at += text.codePointAt(at)! > 0xffff ? 2 : 1) chars += 1
  const lines = inputText(text).replace(/\n$/, '').split('\n')
  return { chars, lines: lines.length, head: [...(lines.find((line) => line.trim()) ?? '').trim().slice(0, HEAD_CHARS * 2)].slice(0, HEAD_CHARS).join('') }
}

export function isLongText(text: string): boolean {
  const { chars, lines } = measureText(text)
  return chars > LONG_TEXT_CHARS || lines > LONG_TEXT_LINES
}

/** The text files kept in this browser with a draft or an unsent message; anything malformed is left out. */
export function storedTexts(value: unknown): TurnText[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const text = entry as Partial<TurnText> | null
    if (!text || typeof text !== 'object' || typeof text.textId !== 'string' || !text.textId || typeof text.url !== 'string') return []
    return [{ textId: text.textId, name: typeof text.name === 'string' ? text.name : '', size: Number(text.size) || 0,
      chars: Number(text.chars) || 0, lines: Number(text.lines) || 0, head: typeof text.head === 'string' ? text.head : '', url: text.url }]
  })
}

export const textIds = (texts: readonly { textId: string }[] | undefined): string[] => (texts ?? []).map((text) => text.textId)
