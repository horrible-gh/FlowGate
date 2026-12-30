// Reads one manuscript page: splits it at its headings and turns the parts into HTML and search text.
import { Marked } from 'marked'

const KEY_NAME = /^(Ctrl|Cmd|Alt|Shift|Enter|Esc|Space|Tab|Delete|Backspace|Home|End|F\d{1,2}|[←→↑↓])$/

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }
export const escapeHtml = (text) => text.replace(/[&<>"]/g, (char) => ESCAPES[char])

/** The text a reader sees in inline tokens. */
export const plainText = (tokens) =>
  tokens.map((token) => (token.type === 'br' ? ' ' : token.tokens ? plainText(token.tokens) : token.text)).join('')

/** Names of buttons and messages stand in 「」; the ones inside code stay as they are. */
const markLabels = (html) =>
  html.replace(/<code>.*?<\/code>|「(?:<code>.*?<\/code>|[^「」])*」/gs, (part) =>
    part.startsWith('「') ? `<span class="ql">${part}</span>` : part)

const isKey = (text) => {
  const parts = text.split('+')
  return KEY_NAME.test(parts[0]) && parts.every((part) => KEY_NAME.test(part) || part.length === 1)
}

const keysHtml = (text) =>
  (text.length === 1 ? [text] : text.split('+')).map((key) => `<kbd>${escapeHtml(key)}</kbd>`).join('+')

/**
 * @param source the Markdown text
 * @param words the `manuscript` part of the language's ui.json
 * @param resolveLink gives the address of a link target
 * @param placeFigure gives the address of a picture by name, or null when there is no picture yet
 */
export function readPage(source, { words, resolveLink, placeFigure }) {
  let inKeyColumn = false

  const readFigure = (token) => {
    if (token.type !== 'blockquote' || !token.text.startsWith(`[${words.figure} `)) return null
    const [, name, caption] = token.text.match(/^\[\S+ ([A-Za-z0-9-]+)\]\s*(.+)$/s) ?? []
    if (!name || !caption.startsWith(words.figureCaption)) throw new Error(`unreadable picture line: ${token.text}`)
    return { name, caption: caption.slice(words.figureCaption.length).trim() }
  }

  const marked = new Marked({
    renderer: {
      heading({ tokens, depth }) {
        return `<h${depth}>${inline(this, tokens)}</h${depth}>\n`
      },
      paragraph({ tokens }) {
        return `<p>${inline(this, tokens)}</p>\n`
      },
      text(token) {
        return token.tokens ? inline(this, token.tokens) : false
      },
      codespan({ text }) {
        return inKeyColumn || isKey(text) ? keysHtml(text) : `<code>${escapeHtml(text)}</code>`
      },
      code({ text }) {
        return `<div class="msg">${escapeHtml(text)}</div>\n`
      },
      html({ text }) {
        return escapeHtml(text)
      },
      link({ href, tokens }) {
        return `<a href="${escapeHtml(resolveLink(href))}">${this.parser.parseInline(tokens)}</a>`
      },
      blockquote(token) {
        const figure = readFigure(token)
        if (!figure) return `<div class="note">${this.parser.parse(token.tokens)}</div>\n`
        const picture = placeFigure(figure.name)
        return picture ? `<div class="fig"><img src="${escapeHtml(picture)}" alt="${escapeHtml(figure.caption)}"></div>\n` : ''
      },
      table({ header, rows }) {
        const titles = header.map((cell) => plainText(cell.tokens))
        const kinds = ['tw', titles.length > 2 && 't3', titles[0] === words.keyColumn && 'kt'].filter(Boolean)
        const body = rows.map((row) => `<tr>${row.map((cell, column) => {
          inKeyColumn = titles[column].endsWith(words.keyColumn)
          const content = inline(this, cell.tokens)
          inKeyColumn = false
          return `<td data-l="${escapeHtml(titles[column])}">${content && `<span>${content}</span>`}</td>`
        }).join('')}</tr>\n`).join('')
        const head = header.map((cell) => `<th>${inline(this, cell.tokens)}</th>`).join('')
        return `<div class="${kinds.join(' ')}"><table><thead><tr>${head}</tr></thead><tbody>\n${body}</tbody></table></div>\n`
      },
    },
  })
  const inline = (renderer, tokens) => markLabels(renderer.parser.parseInline(tokens))
  const render = (tokens) => marked.parser(tokens)

  /** One line of search text per paragraph, list item and table row. */
  const searchLines = (tokens) => tokens.flatMap((token) => {
    switch (token.type) {
      case 'heading': case 'paragraph': return [plainText(token.tokens)]
      case 'text': return [token.tokens ? plainText(token.tokens) : token.text]
      case 'code': return [token.text]
      case 'list': return token.items.flatMap((item) => searchLines(item.tokens))
      case 'table': return token.rows.map((row) => row.map((cell) => plainText(cell.tokens)).filter(Boolean).join(' · '))
      case 'blockquote': return readFigure(token) ? [] : searchLines(token.tokens)
      default: return []
    }
  })

  /** A step shows what should appear and what to do otherwise in boxes; a picture stays outside of them. */
  const renderStep = (tokens) => {
    const boxes = { [words.expected]: 'g', [words.trouble]: 'r' }
    const groups = [{ tokens: [] }]
    for (const token of tokens) {
      if (token.type === 'heading') groups.push({ box: boxes[plainText(token.tokens)], tokens: [] })
      else if (readFigure(token)) groups.push({ tokens: [] })
      groups.at(-1).tokens.push(token)
    }
    return groups.map(({ box, tokens: part }) =>
      box ? `<div class="chk"><div class="${box}">${render(part)}</div></div>\n` : render(part)).join('')
  }

  const tokens = marked.lexer(source)
  // An item with a block below its text is a "loose" one; its text needs no paragraph of its own.
  marked.walkTokens(tokens, (token) => {
    if (token.type === 'list_item' && token.tokens[0]?.type === 'paragraph') token.tokens[0].type = 'text'
  })

  const [first, ...rest] = tokens.filter((token) => token.type !== 'space')
  if (first?.type !== 'heading' || first.depth !== 1) throw new Error('the page does not start with its title')

  const [stepBefore, stepAfter] = words.step.split('{number}')
  const page = { titleHtml: render([first]), intro: [], sections: [], render, searchLines }
  let headings = 0
  for (const token of rest) {
    if (token.type === 'heading' && token.depth <= 2) {
      const title = plainText(token.tokens)
      const number = title.startsWith(stepBefore) && title.slice(stepBefore.length).match(/^\d+/)?.[0]
      const prefix = `${stepBefore}${number}${stepAfter}`
      const isStep = Boolean(number) && title.startsWith(prefix)
      page.sections.push({
        title,
        titleHtml: marked.parseInline(token.text),
        id: isStep ? `s${number}` : `h${++headings}`,
        step: isStep ? { number, prefix, name: title.slice(prefix.length) } : null,
        tokens: [],
      })
    } else {
      (page.sections.at(-1)?.tokens ?? page.intro).push(token)
    }
  }
  for (const section of page.sections) section.titleHtml = markLabels(section.titleHtml)
  page.renderSection = ({ id, title, titleHtml, step, tokens: part }) => step
    ? `<section class="st" id="${id}"><i aria-hidden="true">${step.number}</i><h2><span class="vh">${escapeHtml(step.prefix)}</span>${
      titleHtml.slice(escapeHtml(step.prefix).length)}</h2>\n${renderStep(part)}</section>\n`
    : `<h2 id="${id}">${titleHtml}</h2>\n${render(part)}`
  return page
}
