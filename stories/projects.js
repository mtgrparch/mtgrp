#!/usr/bin/env node
// Prints PROJECTS from script.js as JSON (with each project's slug), so the
// story renderer uses exactly the same facts as the website.
//     node stories/projects.js
const fs = require('fs');
const path = require('path');

const src = fs.readFileSync(path.join(__dirname, '..', 'script.js'), 'utf8');
function extractBlock(startText, open) {
  const start = src.indexOf(startText);
  if (start < 0) throw new Error(`"${startText}" not found in script.js`);
  const close = { '[': ']', '{': '}' }[open];
  let i = src.indexOf(open, start + startText.length - 1), depth = 0, j = i;
  for (; j < src.length; j++) {
    if (src[j] === open) depth++;
    if (src[j] === close && --depth === 0) break;
  }
  return src.slice(start, j + 1);
}
const { PROJECTS, projectSlug } = Function([
  extractBlock('const PROJECTS = [', '['),
  extractBlock('function projectSlug(', '{'),
  'return { PROJECTS, projectSlug };',
].join(';\n'))();

process.stdout.write(JSON.stringify(PROJECTS.map(p => ({ ...p, slug: projectSlug(p) }))));
