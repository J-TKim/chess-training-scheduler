// Test harness for test_close_day.py: runs a rendered Chess King snippet in Node against a fake
// learn.chessking.com tasks page. Courses, task lists and task XML come from ck_browser.json,
// which holds made-up captions, task ids and positions only.
// Usage: node ck_browser.cjs <snippet.js> <ck_browser.json>
const fs = require('fs');

const [snippetPath, fixturePath] = process.argv.slice(2);
const fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));

// The browser's DOMParser is not in Node, so this is a small stand-in that supports what the
// snippet uses: children, tagName, getAttribute and querySelector with "a > b" or "a".
const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" };
const decode = text => text.replace(/&(amp|lt|gt|quot|apos);/g, (_, name) => ENTITIES[name]);

class Element {
  constructor(tagName, attributes, parent) {
    this.tagName = tagName;
    this.attributes = attributes;
    this.parent = parent;
    this.children = [];
  }

  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
  }

  querySelector(selector) {
    const steps = selector.split('>').map(step => step.trim());
    const fits = node => {
      let at = node;
      for (let i = steps.length - 1; i >= 0; i--) {
        if (!at || at.tagName !== steps[i]) return false;
        at = at.parent;
      }
      return true;
    };
    const visit = nodes => {
      for (const node of nodes) {
        if (fits(node)) return node;
        const found = visit(node.children);
        if (found) return found;
      }
      return null;
    };
    return visit(this.children);
  }
}

const parseXml = text => {
  const doc = new Element('#document', {}, null);
  let current = doc;
  for (const [, closing, name, rest, selfClosing] of text.matchAll(/<(\/?)([A-Za-z_][\w.-]*)([^>]*?)(\/?)>/g)) {
    if (closing) {
      current = current.parent;
      continue;
    }
    const attributes = {};
    for (const [, key, value] of rest.matchAll(/([\w:.-]+)="([^"]*)"/g)) attributes[key] = decode(value);
    const node = new Element(name, attributes, current);
    current.children.push(node);
    if (!selfClosing) current = node;
  }
  return doc;
};

globalThis.DOMParser = class {
  parseFromString(text) {
    return parseXml(text);
  }
};

// The course page carries the course tree on one "items: [...]" line, like the real page, and the
// sign-in state as isFullCourseAccess (fixture "access": false is a signed-out tab, null leaves it out).
const access = fixture.access === undefined ? true : fixture.access;
let elapsed = 0;
if (fixture.elapsed) Date.now = () => elapsed;
const requests = [];
const delay = globalThis.setTimeout;
globalThis.setTimeout = (fn, ms, ...args) => {
  if (ms) requests.push(['timer', ms]);
  return delay(fn, ms, ...args);
};
const abortAfter = AbortSignal.timeout.bind(AbortSignal);
AbortSignal.timeout = ms => {
  requests.push(['abort', ms]);
  return abortAfter(ms);
};
globalThis.fetch = async (url, options) => {
  const course = String(url).split('/').pop();
  requests.push(['page', Number(course), !!options.signal]);
  if (fixture.elapsed) elapsed += fixture.elapsed[`page/${course}`] || 0;
  if (fixture.pageErrors?.[course]) throw new Error(fixture.pageErrors[course]);
  const courseAccess = (fixture.courseAccess || {})[course] ?? access;
  const flag = courseAccess === null ? '' : `  isFullCourseAccess: ${courseAccess},\n`;
  const html = `<script>\nvar courseData = {\n  id: ${course},\n${flag}  items: ${JSON.stringify(fixture.courses[course])},\n};\n</script>`;
  return { text: async () => html };
};

// The knockout view model answers fetchTask asynchronously, like the site's client.
// An unknown task answers without a task, which makes the snippet's XML read fail. A task listed in
// fixture "hang" never answers, like the client retrying a 422 while signed out. Calls are counted on stderr.
let calls = 0;
const hang = new Set(fixture.hang || []);
const vm = {
  loadLesson() {},
  tC: {
    fetchTask(course, lesson, task, mode, listOnly, done) {
      calls += 1;
      const key = `${course}/${listOnly ? lesson : task}`;
      requests.push(['task', key]);
      if (hang.has(key)) return;
      if (fixture.elapsed) elapsed += fixture.elapsed[key] || 0;
      const answer = listOnly ? { taskList: fixture.taskLists[`${course}/${lesson}`] || [] } : { task: fixture.tasks[`${course}/${task}`] };
      if (listOnly && fixture.missingTaskList === key) delete answer.taskList;
      setTimeout(() => done(answer), 0);
    },
  },
};
globalThis.ko = { contextFor: () => ({ $root: vm }) };
globalThis.document = { querySelectorAll: () => [{}] };

(async () => {
  const output = await eval(fs.readFileSync(snippetPath, 'utf8'));
  process.stderr.write(JSON.stringify(requests) + '\n');
  process.stdout.write(output, () => {
    process.stderr.write(`fetchTask calls: ${calls}\n`, () => process.exit(0));
  });
})();
