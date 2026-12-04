// Test harness: drives the real app/static/js/ouija.js under Node with a tiny DOM stub.
// stdin: JSON {"keys": [...]}  stdout: JSON {"callbacks": [...], "final": str, "display": str, "error": str|null}
const path = require('path');
const OuijaBoard = require(path.resolve(__dirname, '../../app/static/js/ouija.js'));

globalThis.setTimeout = () => 0; // skip the 200ms highlight timer

class El {
  constructor(doc) {
    this.ownerDocument = doc;
    this.children = [];
    this.listeners = {};
    this.attrs = {};
    this.dataset = {};
    this.className = '';
    this._text = '';
    this.classList = { add() {}, remove() {} };
    this.style = { setProperty() {} };
  }
  set innerHTML(_v) { throw new Error('innerHTML assignment is forbidden'); }
  get innerHTML() { return ''; }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML is forbidden'); }
  set outerHTML(_v) { throw new Error('outerHTML assignment is forbidden'); }
  set textContent(v) { this._text = String(v); if (v === '') this.children = []; }
  get textContent() { return this._text; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  focus() {}
}

function walk(el, out) {
  if (el.dataset && el.dataset.key) out[el.dataset.key] = el;
  el.children.forEach((c) => walk(c, out));
  return out;
}

let input = '';
process.stdin.on('data', (d) => (input += d));
process.stdin.on('end', () => {
  const { keys } = JSON.parse(input);
  const result = { callbacks: [], final: '', display: '', error: null };
  try {
    const doc = { createElement: () => new El(doc) };
    const container = new El(doc);
    const board = new OuijaBoard(container, (v) => result.callbacks.push(v));
    const cells = walk(container, {});
    for (const k of keys) {
      cells[k].listeners.click.forEach((fn) => fn({}));
    }
    result.final = board.value;
    result.display = board.display.textContent;
  } catch (e) {
    result.error = String(e && e.message || e);
  }
  process.stdout.write(JSON.stringify(result));
});
