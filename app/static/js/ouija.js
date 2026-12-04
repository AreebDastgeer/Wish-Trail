/* Ouija letter-selection component. Self-contained, no dependencies. */
class OuijaBoard {
  static COLUMNS = 7;
  static MAX_LENGTH = 64;

  constructor(containerEl, onSelectCallback) {
    this.container = containerEl;
    this.onSelect = typeof onSelectCallback === 'function' ? onSelectCallback : () => {};
    this.buffer = '';
    this.cells = [];
    this.reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    this._render();
  }

  get value() {
    return this.buffer;
  }

  _render() {
    const doc = this.container.ownerDocument;
    const keys = [];
    for (let i = 0; i < 26; i++) keys.push(String.fromCharCode(65 + i));
    keys.push('SPACE', 'DELETE');

    this.container.textContent = '';

    const grid = doc.createElement('div');
    grid.className = 'ouija-grid' + (this.reducedMotion ? ' ouija-reduced-motion' : '');
    grid.setAttribute('role', 'grid');
    grid.setAttribute('aria-label', 'Letter selection board');
    grid.style.setProperty('--ouija-columns', String(OuijaBoard.COLUMNS));

    for (let r = 0; r < keys.length; r += OuijaBoard.COLUMNS) {
      const row = doc.createElement('div');
      row.className = 'ouija-row';
      row.setAttribute('role', 'row');
      keys.slice(r, r + OuijaBoard.COLUMNS).forEach((key) => {
        const cell = doc.createElement('div');
        cell.className = 'ouija-cell';
        cell.setAttribute('role', 'gridcell');
        cell.setAttribute('tabindex', '0');
        cell.setAttribute('aria-label', key);
        cell.dataset.key = key;
        cell.textContent = key === 'SPACE' ? '\u2423' : key === 'DELETE' ? '\u232B' : key;
        cell.addEventListener('click', () => this._select(key, cell));
        cell.addEventListener('keydown', (e) => this._onKeyDown(e, cell, key));
        row.appendChild(cell);
        this.cells.push(cell);
      });
      grid.appendChild(row);
    }
    this.container.appendChild(grid);

    this.display = doc.createElement('div');
    this.display.className = 'ouija-display';
    this.display.setAttribute('role', 'status');
    this.display.setAttribute('aria-live', 'polite');
    this.container.appendChild(this.display);
    this._updateDisplay();
  }

  _onKeyDown(e, cell, key) {
    const idx = this.cells.indexOf(cell);
    const n = this.cells.length;
    let next = null;
    switch (e.key) {
      case 'ArrowRight': next = (idx + 1) % n; break;
      case 'ArrowLeft': next = (idx - 1 + n) % n; break;
      case 'ArrowDown': next = (idx + OuijaBoard.COLUMNS) % n; break;
      case 'ArrowUp': next = (idx - OuijaBoard.COLUMNS + n) % n; break;
      case 'Enter':
      case ' ':
      case 'Spacebar':
        e.preventDefault();
        this._select(key, cell);
        return;
      default: return;
    }
    e.preventDefault();
    this.cells[next].focus();
  }

  _select(key, cell) {
    if (key === 'DELETE') {
      this.buffer = this.buffer.slice(0, -1);
    } else if (this.buffer.length < OuijaBoard.MAX_LENGTH) {
      this.buffer += key === 'SPACE' ? ' ' : key;
    }
    if (cell && !this.reducedMotion) {
      cell.classList.add('ouija-selected');
      setTimeout(() => cell.classList.remove('ouija-selected'), 200);
    }
    this._updateDisplay();
    this.onSelect(this.buffer);
  }

  _updateDisplay() {
    this.display.textContent = this.buffer;
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = OuijaBoard;
}
