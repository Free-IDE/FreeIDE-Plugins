// Test the actual browser script with a minimal DOM; no browser or network needed.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const element = (value = '') => ({ value, hidden: false, textContent: '', events: {}, addEventListener(event, callback) { this.events[event] = callback; } });
const elements = { search: element(), category: element(), target: element(), 'result-count': element(), empty: element() };
const cards = [
  { hidden: false, dataset: { search: 'side panel example free-ide counter', category: 'examples', targets: 'android-arm64-v8a windows-x86_64-msvc' } },
  { hidden: false, dataset: { search: 'editor formatter ada', category: 'editor', targets: 'windows-x86_64-msvc' } },
];
const document = { getElementById: id => elements[id], querySelectorAll: () => cards };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8'), { document });
assert.equal(elements['result-count'].textContent, '2 plugins');
elements.search.value = 'SIDE counter';
elements.search.events.input();
assert.deepEqual(cards.map(c => c.hidden), [false, true]);
assert.equal(elements['result-count'].textContent, '1 plugin');
elements.category.value = 'editor';
elements.category.events.change();
assert.deepEqual(cards.map(c => c.hidden), [true, true]);
assert.equal(elements.empty.hidden, false);
elements.search.value = '';
elements.target.value = 'android-arm64-v8a';
elements.target.events.change();
assert.equal(elements['result-count'].textContent, '0 plugins');
elements.category.value = '';
elements.category.events.change();
assert.deepEqual(cards.map(c => c.hidden), [false, true]);
elements.target.value = '';
elements.search.value = '<script>';
elements.search.events.input();
assert.equal(elements['result-count'].textContent, '0 plugins');
console.log('search tests: passed (terms, category, platform, empty state, literal input)');
