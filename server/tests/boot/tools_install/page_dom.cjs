// A small DOM for wizard_page.cjs: only what the install page uses.
'use strict';
const assert = require('node:assert/strict');

let focused = null;
const heard = {};

class Element {
  constructor(tag) {
    Object.assign(this, { tag, id: '', className: '', type: '', value: '', hidden: false, disabled: false, checked: false });
    Object.assign(this, { nodes: [], parent: null, attributes: {}, dataset: {}, style: {}, listeners: {} });
    this.classList = {
      toggle: (name, on) => {
        const names = new Set(this.className.split(' ').filter(Boolean));
        if (on) names.add(name); else names.delete(name);
        this.className = [...names].join(' ');
      },
      add: (...names) => names.forEach((name) => this.classList.toggle(name, true)),
      remove: (...names) => names.forEach((name) => this.classList.toggle(name, false)),
    };
  }
  get children() { return this.nodes.filter((node) => node instanceof Element); }
  get cells() { return this.children; }
  get value() { return this.held; }
  set value(value) { this.held = String(value); }
  get textContent() { return this.nodes.map((node) => (node instanceof Element ? node.textContent : node)).join(''); }
  set textContent(text) { this.nodes = text === '' ? [] : [String(text)]; }
  set innerHTML(html) { assert.equal(html, ''); this.nodes = []; }
  append(...nodes) { for (const node of nodes) { if (node instanceof Element) node.parent = this; this.nodes.push(node); } }
  appendChild(node) { this.append(node); }
  added(tag) { const node = new Element(tag); this.append(node); return node; }
  insertRow() { return this.added('tr'); }
  insertCell() { return this.added('td'); }
  replaceWith(node) { this.parent.nodes[this.parent.nodes.indexOf(this)] = node; node.parent = this.parent; }
  remove() { this.parent.nodes.splice(this.parent.nodes.indexOf(this), 1); }
  setAttribute(name, value) { this.attributes[name] = value; }
  outline() {
    const { tag, id, className, hidden, disabled, href, attributes, dataset, style } = this;   // not checked, as in a browser
    return [tag, id, className, hidden, disabled, href, attributes, dataset, style,
      this.nodes.map((node) => (node instanceof Element ? node.outline() : node))];
  }
  isEqualNode(other) { return JSON.stringify(this.outline()) === JSON.stringify(other.outline()); }
  all() { return this.children.flatMap((node) => [node, ...node.all()]); }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  fire(type) { for (const listener of this.listeners[type] || []) listener({ target: this, preventDefault() {} }); }
  click() { if (!this.disabled) this.fire('click'); }
  focus() { if (!this.disabled) focused = this; }
  select() { this.focus(); }
  // Only the selectors of the page: a class or a data-key.
  matches(selector) {
    const key = selector.match(/^\[data-key="(.*)"\]$/);
    return key ? this.dataset.key === key[1] : this.className.split(' ').includes(selector.slice(1));
  }
  closest(selector) { return this.matches(selector) ? this : this.parent && this.parent.closest(selector); }
}

function parse(html) {
  const root = new Element('root');
  let at = root;
  for (const [, close, tag, rest, text] of html.matchAll(/<(\/?)([a-z][a-z0-9]*)([^>]*)>|([^<]+)/g)) {
    if (text !== undefined) { if (text.trim()) at.append(text); continue; }
    if (close) { at = at.parent; continue; }
    const node = at.added(tag);
    for (const [, name, value = ''] of rest.matchAll(/([a-z-]+)(?:="([^"]*)")?/g)) {
      if (name === 'hidden' || name === 'disabled') node[name] = true;
      else if (name === 'class') node.className = value;
      else if (name === 'id' || name === 'type' || name === 'value') node[name] = value;
      else node.attributes[name] = value;
    }
    if (tag === 'option' && !at.value) at.value = node.value;
    if (!['input', 'meta'].includes(tag)) at = node;
  }
  assert.equal(at, root, 'unbalanced tags');
  return root;
}

function documentOf(body, find, execCommand) {
  return {
    body, execCommand,
    getElementById: (id) => find(id) || null,
    createElement: (tag) => new Element(tag),
    get activeElement() { return body.all().includes(focused) ? focused : body; },
    addEventListener: (type, listener) => (heard[type] ||= []).push(listener),
    querySelectorAll: () => body.all().filter((node) => 'data-back' in node.attributes),
    querySelector: (selector) => find('step-6').all().find((node) => node.matches(selector.replace('#step-6 ', ''))) || null,
  };
}
const notify = (type, event) => { for (const listener of heard[type] || []) listener(event); };

module.exports = { Element, parse, documentOf, notify };
