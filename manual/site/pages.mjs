// The HTML of the pages: the frame around every page, the start page, a manuscript page and the search page.
import { posix } from 'node:path'
import { escapeHtml, plainText } from './markdown.mjs'

const ICONS = {
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
  language: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  start: '<path d="M5 21V4h13l-3 4 3 4H5"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  cards: '<circle cx="12" cy="5" r="2.4"/><circle cx="5" cy="18" r="2.4"/><circle cx="19" cy="18" r="2.4"/><path d="M12 7.5v4M7.1 16.5l3-3M16.9 16.5l-3-3"/>',
  run: '<path d="M7 4v16l13-8z"/>',
  git: '<circle cx="6" cy="5" r="2"/><circle cx="18" cy="6" r="2"/><circle cx="7" cy="19" r="2"/><path d="M6 7v5c0 2 1 4 4 4h4c3 0 4-2 4-4V8"/>',
  ai: '<rect x="5" y="7" width="14" height="11" rx="3"/><path d="M9 12h.01M15 12h.01M9 15h6M12 3v4M4 10H2M22 10h-2"/>',
  shortcuts: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M8 14h8"/>',
  trouble: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01"/>',
}
const icon = (name) => (ICONS[name] ? `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>` : '')

/**
 * The address of `to` as seen from the page at `from`; both are paths below the site's root.
 * A folder is addressed by its index.html: a browser that opens the files would list the folder instead.
 */
export function relativeUrl(from, to) {
  return posix.relative(`/${from}`, `/${to.endsWith('/') ? `${to}index.html` : to}`)
}

/**
 * The pages of one language.
 * @param site `{ toc, ui, version, searchUrl, languages }`; every page of `toc` carries its `section`, and `languages`
 *   are all languages of the site: `{ language, name, homeUrl, urls }`
 */
export function createPages({ toc, ui, version, searchUrl, languages }) {
  const pages = toc.sections.flatMap((section) => section.pages)

  const searchBox = (from, className) =>
    `<form class="${className}" action="${relativeUrl(from, searchUrl)}" role="search">${icon('search')}<input name="q" type="search" placeholder="${
      escapeHtml(ui.search)}" aria-label="${escapeHtml(ui.searchLabel)}"></form>`

  /** Leads to the same page in the other languages, or to their start page when they lack it. */
  const languageMenu = (from) => {
    if (languages.length < 2) return ''
    const links = languages.map(({ language, name, homeUrl, urls }) => {
      const same = language + from.slice(toc.language.length)
      const current = language === toc.language ? ' aria-current="true"' : ''
      return `<a href="${relativeUrl(from, urls.includes(same) ? same : homeUrl)}" lang="${language}" hreflang="${language}"${current}>${
        escapeHtml(name)}</a>`
    })
    const { name } = languages.find(({ language }) => language === toc.language)
    return `<details class="lg"><summary aria-label="${escapeHtml(`${ui.language}: ${name}`)}">${icon('language')}<span>${
      escapeHtml(name)}</span></summary><div>${links.join('')}</div></details>`
  }

  const frame = ({ url, title, inside, isHome = false, scripts = [] }) => `<!doctype html>
<html lang="${toc.language}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escapeHtml(isHome ? toc.title : `${title} - ${toc.title}`)}</title>
<link rel="stylesheet" href="${relativeUrl(url, 'assets/site.css')}">
</head>
<body>
<header class="hd">${isHome ? '' : `<button class="mb" type="button" aria-label="${escapeHtml(ui.contents)}" aria-expanded="false">${icon('menu')}</button>`
}<a class="brand" href="${relativeUrl(url, toc.home.url)}"><i>FG</i><span>${escapeHtml(toc.title)}</span></a><span class="ver">v${escapeHtml(version)}</span>${
  isHome ? '' : searchBox(url, 'hs')}${languageMenu(url)}</header>
${inside}
${[...scripts, 'assets/site.js'].map((path) => `<script src="${relativeUrl(url, path)}"></script>`).join('\n')}
</body>
</html>
`

  const navigation = (current) => {
    const link = (page, attributes = '') =>
      `<a href="${relativeUrl(current, page.url)}"${attributes}${page.url === current ? ' aria-current="page"' : ''}>${escapeHtml(page.title)}</a>`
    const groups = toc.sections.map((section) => (section.pages.length === 1
      ? link(section.pages[0], ' class="one"')
      : `<h4>${escapeHtml(section.title)}</h4><div class="g">${section.pages.map((page) => link(page)).join('')}</div>`))
    return `<nav class="nav" aria-label="${escapeHtml(ui.contents)}">\n${groups.join('\n')}\n</nav>`
  }

  const neighbours = (page) => {
    if (page.section.pages.length === 1) return ''
    const at = pages.indexOf(page)
    const link = (other, attributes) => (other
      ? `<a${attributes} href="${relativeUrl(page.url, other.url)}"><small>${escapeHtml(other.section.title)}</small>${escapeHtml(other.title)}</a>`
      : '')
    return `<div class="pn">${link(pages[at - 1], '')}${link(pages[at + 1], ' class="nx"')}</div>\n`
  }

  const manuscriptPage = (page, content) => {
    const headings = content.sections.map(({ id, title }) => `<a href="#${id}">${escapeHtml(title)}</a>`).join('')
    const crumb = page.section.pages.length > 1 ? `<p class="crumb">${escapeHtml(page.section.title)}</p>` : ''
    return frame({
      url: page.url,
      title: page.title,
      inside: `<div class="wrap">${navigation(page.url)}<main class="body"><article>
${crumb}${content.titleHtml}${content.render(content.intro)}${content.sections.map(content.renderSection).join('')}${neighbours(page)}</article>
<aside class="toc" aria-label="${escapeHtml(ui.onThisPage)}">${headings && `<b>${escapeHtml(ui.onThisPage)}</b>${headings}`}</aside></main></div>`,
    })
  }

  /**
   * The start page. A heading named like a section of the contents becomes a card with that section's icon;
   * a list of links with a description becomes large links, the first one over the full width.
   * @param stepsOf gives the names of the steps of a page by its address
   */
  const homePage = (content, stepsOf) => {
    const largeLinks = (list) => {
      const entries = list.items.map((item) => {
        const [link, ...description] = item.tokens[0].tokens
        const url = content.resolvePage(link.href)
        const steps = stepsOf(url).map((step) => `<li>${escapeHtml(step)}</li>`).join('')
        return `<a class="go" href="${relativeUrl(toc.home.url, url)}"><b>${escapeHtml(plainText([link]))}${icon('arrow')}</b><p>${
          escapeHtml(plainText(description).replace(/^:\s*/, ''))}</p>${steps && `<ol>${steps}</ol>`}</a>`
      })
      const [first, ...others] = entries
      return `${first}\n${others.length ? `<div class="two">${others.join('\n')}</div>\n` : ''}`
    }
    const isDescribedLinks = (token) => token.type === 'list'
      && token.items.every(({ tokens: [text] }) => text?.tokens?.[0]?.type === 'link' && text.tokens.length > 1)
    const cardLinks = (token) => token.items.map((item) => content.render([item.tokens[0]])).join('')

    const parts = content.sections.map((section) => {
      const listed = toc.sections.find(({ title }) => title === section.title)
      if (listed) {
        const inside = section.tokens.map((token) => (token.type === 'list' ? cardLinks(token) : content.render([token]))).join('')
        return { card: `<section class="gc"><h2>${icon(listed.id)}${section.titleHtml}</h2>${inside}</section>\n` }
      }
      const inside = section.tokens.map((token) => (isDescribedLinks(token) ? largeLinks(token) : content.render([token]))).join('')
      return { html: `<h2>${section.titleHtml}</h2>\n${inside}` }
    })
    const before = parts.filter(({ html }) => html).map(({ html }) => html).join('')
    const cards = parts.filter(({ card }) => card).map(({ card }) => card).join('')
    return frame({
      url: toc.home.url,
      title: toc.home.title,
      isHome: true,
      inside: `<main class="home">${content.titleHtml}${content.render(content.intro).replace('<p>', '<p class="lead">')}${
        searchBox(toc.home.url, 'bs')}\n${before}<div class="gr">\n${cards}</div></main>`,
    })
  }

  const searchPage = (dataUrl) => frame({
    url: searchUrl,
    title: ui.search,
    scripts: [dataUrl],
    inside: `<div class="wrap">${navigation(searchUrl)}<main class="body"><article><h1>${escapeHtml(ui.search)}</h1>
<div class="bs">${icon('search')}<input id="q" type="search" placeholder="${escapeHtml(ui.search)}" aria-label="${escapeHtml(ui.searchLabel)}"></div>
<div id="results" aria-live="polite"></div></article></main></div>`,
  })

  return { manuscriptPage, homePage, searchPage }
}
