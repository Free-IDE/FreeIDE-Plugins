'use strict';

const search = document.getElementById('search');
const category = document.getElementById('category');
const target = document.getElementById('target');
const cards = Array.from(document.querySelectorAll('.plugin'));
const count = document.getElementById('result-count');
const empty = document.getElementById('empty');

function filterPlugins() {
  const terms = search.value.trim().toLocaleLowerCase('en').split(/\s+/u).filter(Boolean);
  let visible = 0;
  for (const card of cards) {
    const matches = terms.every(term => card.dataset.search.includes(term))
      && (!category.value || card.dataset.category === category.value)
      && (!target.value || card.dataset.targets.split(' ').includes(target.value));
    card.hidden = !matches;
    if (matches) visible += 1;
  }
  count.textContent = `${visible} plugin${visible === 1 ? '' : 's'}`;
  empty.hidden = visible !== 0;
}

search.addEventListener('input', filterPlugins);
category.addEventListener('change', filterPlugins);
target.addEventListener('change', filterPlugins);
filterPlugins();
