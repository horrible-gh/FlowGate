// the GFM renderer of the document viewer (features/documentWindow/MdViewer.vue: GitHub-Flavored
// Markdown, a code block in its copy wrapper) as one shared factory, so the run result details render the AI messages
// with the same renderer. `safe` is for text no person wrote in this screen (an AI's message): raw HTML in it is shown as
// text and a link or image whose address is not http(s) / mailto / a page anchor is shown as its text only.
import { Marked, type Token, type Tokens } from 'marked'

export interface MarkdownRendererOptions {
  /** The code block copy button's label, read at each parse (it follows the current language). */
  readonly copyLabel: () => string
  /** Escape raw HTML and drop unsafe link / image addresses. */
  readonly safe?: boolean
  /**
   * Open http(s) / mailto links in a new window (`target="_blank"`), so a click does not take the app's own tab
   * to that address. A page anchor (`#…`) and any other address keep the default link. `safe` already does this.
   */
  readonly newWindowLinks?: boolean
  /**
   * Draws a link itself (for the chat's `fg-attachment:` file chips). `inner` is the link text already
   * rendered to HTML, `text` the link text as written. Null leaves the link to the renderer (the safe rule included);
   * the returned HTML is used as is, so the caller escapes what it puts in.
   */
  readonly link?: (href: string, inner: string, text: string) => string | null
}

export function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

const SAFE_HREF = /^(https?:|mailto:|#)/i
const NEW_WINDOW_HREF = /^(https?:|mailto:)/i

function newWindowAnchor(href: string, title: string | null | undefined, inner: string): string {
  const titled = title ? ` title="${escapeHtml(title)}"` : ''
  return `<a href="${escapeHtml(href)}"${titled} target="_blank" rel="noopener noreferrer">${inner}</a>`
}

// CommonMark leaves `**` as written when a punctuation mark is on its inner side and a letter on its outer side.
// Korean, Chinese and Japanese put no space there (a particle follows the closing `**` directly), so an AI's
// `**[Save]**` with a particle after it showed its asterisks. Only that case is decided here.
const CJK = '\\p{Script=Hangul}\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}'
const STARTS_WITH_CJK = new RegExp(`^[${CJK}]`, 'u')
const ENDS_WITH_CJK = new RegExp(`[${CJK}]$`, 'u')
const STARTS_WITH_MARK = /^[\p{P}\p{S}]/u
const ENDS_WITH_MARK = /[\p{P}\p{S}]$/u
const STARTS_WITH_CLOSING_BRACKET = /^[\p{Pe}\p{Pf}]/u
const ENDS_WITH_OPENING_BRACKET = /[\p{Ps}\p{Pi}]$/u

/**
 * The length of the bold text `source` starts with when only its CJK neighbour keeps marked from seeing it, else 0
 * (marked's own rule decides). `masked` is `source` with its code, links and escapes masked, at the same length.
 */
function cjkStrongLength(source: string, masked: string, prevChar: string): number {
  if (!/^\*\*[^\s*]/.test(source) || prevChar === '*') return 0
  const inner = masked.slice(2)
  const markFirst = STARTS_WITH_MARK.test(inner)
  const opensAfterCjk = markFirst && ENDS_WITH_CJK.test(prevChar) && !STARTS_WITH_CLOSING_BRACKET.test(inner)
  if (markFirst && !opensAfterCjk && /[^\s\p{P}\p{S}]$/u.test(prevChar)) return 0
  const run = /\*{2,}/.exec(inner)
  if (!run || run[0].length !== 2) return 0
  const before = inner.slice(0, run.index)
  const after = inner.slice(run.index + 2)
  const closesBeforeCjk = ENDS_WITH_MARK.test(before) && !ENDS_WITH_OPENING_BRACKET.test(before) && STARTS_WITH_CJK.test(after)
  const closesAsUsual = !/\s$/.test(before) && (!ENDS_WITH_MARK.test(before) || /^(?:$|[\s\p{P}\p{S}])/u.test(after))
  return closesBeforeCjk || (opensAfterCjk && closesAsUsual) ? run.index + 4 : 0
}

export function createMarkdownRenderer(options: MarkdownRendererOptions): (source: string) => string {
  const renderer = new Marked({ gfm: true })
  renderer.use({
    tokenizer: {
      emStrong(source, maskedSource, prevChar = '') {
        const length = cjkStrongLength(source, maskedSource.slice(-source.length), prevChar)
        // `false` leaves the text to marked's own rule.
        if (length === 0) return false
        const text = source.slice(2, length - 2)
        return { type: 'strong', raw: source.slice(0, length), text, tokens: this.lexer.inlineTokens(text) }
      },
    },
  })
  renderer.use({
    renderer: {
      code({ text, lang }: { text: string; lang?: string }): string {
        const escaped = text
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
        const langClass = lang ? ` class="language-${options.safe ? escapeHtml(lang) : lang}"` : ''
        const label = options.copyLabel()
        return `<div class="code-block-wrapper"><button class="code-copy-btn" type="button" aria-label="${label}" title="${label}">⧉</button><pre><code${langClass}>${escaped}</code></pre></div>`
      },
    },
  })
  if (options.safe) {
    renderer.use({
      renderer: {
        html({ text }: { text: string }): string {
          return escapeHtml(text)
        },
        link(this: { parser: { parseInline(tokens: Token[]): string } }, { href, title, tokens }: Tokens.Link): string {
          const inner = this.parser.parseInline(tokens)
          if (!SAFE_HREF.test(href.trim())) return inner
          return newWindowAnchor(href.trim(), title, inner)
        },
        image({ text }: Tokens.Image): string {
          return escapeHtml(text)
        },
      },
    })
  } else if (options.newWindowLinks) {
    renderer.use({
      renderer: {
        link(this: { parser: { parseInline(tokens: Token[]): string } }, { href, title, tokens }: Tokens.Link): string | false {
          const address = href.trim()
          // `false` leaves a page anchor or another address to marked's own link.
          if (!NEW_WINDOW_HREF.test(address)) return false
          return newWindowAnchor(address, title, this.parser.parseInline(tokens))
        },
      },
    })
  }
  const drawLink = options.link
  if (drawLink) {
    // Registered last, so it is asked first; `false` hands the link back to the renderers above.
    renderer.use({
      renderer: {
        link(this: { parser: { parseInline(tokens: Token[]): string } }, { href, tokens, text }: Tokens.Link): string | false {
          return drawLink(href, this.parser.parseInline(tokens), text) ?? false
        },
      },
    })
  }
  return (source: string) => renderer.parse(source || '') as string
}
