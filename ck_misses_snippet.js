(async () => {
  const started = Date.now();
  const stopAt = started + 100000;
  const FULL = false;
  const KNOWN = {};
  const RANGES = [];
  const MISSES = [];
  if (!MISSES.length) return JSON.stringify({ ok: true, misses: [], failed: [], themes: {} });
  const DECK_SCORE = 0.7;
  const PAGES = [{"course": 24, "kind": "themes", "root": 0, "skip": [], "scan": "attackPool", "chapters": [], "cache": {}}, {"course": 98, "kind": "topics", "root": 0, "skip": [59], "scan": "pool"}, {"course": 42, "kind": "mate", "root": 0, "skip": [], "lessons": [85, 86, 87, 88, 89, 90, 91]}, {"course": 163, "kind": "mate", "root": 0, "skip": [], "lessons": [2, 3]}, {"course": 104, "kind": "mate", "root": 0, "skip": [], "lessons": [3, 4, 5, 6, 7]}, {"course": 9, "kind": "mate", "root": 0, "skip": [], "lessons": [3, 4, 5, 6]}, {"course": 26, "kind": "band", "root": 0, "skip": [], "scan": "allAttackPool", "field": "allAttack", "strict": false, "chapters": [1, 18, 30, 39, 50, 69], "lessons": 64, "first": 2, "last": 77, "cache": {}}, {"course": 99, "kind": "open", "root": 0, "skip": [], "field": "btt", "strict": true, "chapters": [2, 7, 12, 15, 16, 21, 26, 27, 28, 29, 30, 31, 32], "lessons": 27, "first": 3, "last": 34}, {"course": 8, "kind": "chapters", "root": 1, "skip": [], "field": "ctb", "strict": true, "chapters": [2, 9, 14, 15, 22, 27], "lessons": 22, "first": 3, "last": 27}, {"course": 162, "kind": "band", "root": 0, "skip": [], "scan": "protectPool", "field": "protect", "strict": false, "chapters": [1], "lessons": 4, "first": 2, "last": 5, "cache": {}}];
  const byCourse = new Map(PAGES.map(page => [page.course, page]));
  const themesPage = PAGES.find(page => page.kind === 'themes');
  const topicsPage = PAGES.find(page => page.kind === 'topics');
  const COURSES = [themesPage.course, topicsPage.course];
  const mates = new Map(PAGES.filter(page => page.kind === 'mate').map(page => [page.course, page.lessons]));
  const ALL_COURSES = [...COURSES, ...mates.keys()];
  const separate = PAGES.filter(page => page.field);
  const separateCourses = separate.map(page => page.course);
  const strictCourses = separate.filter(page => page.strict).map(page => page.course);
  const POOL_BAND = 10;
  const POOL_BUDGET_MS = 25000;
  const TIMEOUT_MS = 15000;
  const LINE_MOVES = 3;
  const REFUTATION_MOVES = 4;
  try {
    let courseDeadline;
    const remaining = () => courseDeadline - Date.now();
    const timeout = course => {
      if (!separateCourses.includes(course)) return TIMEOUT_MS;
      const left = remaining();
      if (left <= 0) throw new Error(`course ${course} read budget exhausted`);
      return Math.min(TIMEOUT_MS, left);
    };
    const pages = new Map();
    const coursePage = async course => {
      if (!pages.has(course)) {
        const options = { credentials: 'same-origin' };
        if (separateCourses.includes(course)) {
          courseDeadline = Date.now() + POOL_BUDGET_MS;
          if (strictCourses.includes(course)) courseDeadline = Math.min(courseDeadline, stopAt);
          options.signal = AbortSignal.timeout(timeout(course));
        }
        const html = await (await fetch(`/learning/course/${course}`, options)).text();
        timeout(course);
        const flag = html.match(/\bisFullCourseAccess\b["']?\s*[:=]\s*(true|false)\b/);
        let items = null;
        for (const raw of html.split('\n')) {
          const line = raw.trim();
          if (!line.startsWith('items: [')) continue;
          try { items = JSON.parse(line.slice('items:'.length).trim().replace(/,$/, '')); break; } catch (e) {}
        }
        pages.set(course, { access: flag ? flag[1] === 'true' : null, items });
      }
      return pages.get(course);
    };
    const locked = [];
    let mateError = null;
    let mateTime = 0;
    const errors = Object.fromEntries(separateCourses.map(course => [course, null]));
    for (const course of ALL_COURSES) {
      const before = Date.now();
      try {
        if ((await coursePage(course)).access === false) locked.push(course);
      } catch (e) {
        if (FULL || MISSES.length || !mates.has(course)) throw e;
        if (mateError === null) mateError = String((e && e.message) || e);
      }
      if (mates.has(course)) mateTime += Date.now() - before;
    }
    if (locked.length) return JSON.stringify({ ok: false, reason: 'signed out', error: `signed out: isFullCourseAccess is false on course ${locked.join(', ')}` });
    const vm = Array.from(document.querySelectorAll('[data-bind]'))
      .map(el => { try { return ko.contextFor(el).$root; } catch (e) { return null; } })
      .find(root => root && typeof root.loadLesson === 'function');
    if (!vm) throw new Error(`Chess King view model not found; open https://learn.chessking.com/learning/course/${topicsPage.course}/tasks`);
    const fetchTask = (course, lesson, task, listOnly) => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`fetchTask timeout ${course}/${lesson}/${task}`)), timeout(course));
      try {
        vm.tC.fetchTask(course, lesson, task, 'practice', listOnly, data => {
          clearTimeout(timer);
          if (separateCourses.includes(course) && remaining() <= 0) reject(new Error(`course ${course} read budget exhausted`));
          else resolve(data);
        });
      } catch (e) {
        clearTimeout(timer);
        reject(e);
      }
    });
    const courseItems = async course => {
      const page = await coursePage(course);
      if (page.access === false) throw new Error(`signed out on course ${course}`);
      if (!page.items) throw new Error(`course ${course}: courseData items not found`);
      return page.items;
    };
    const leafLessons = (course, nodes, chapter, out, captions = []) => {
      const page = byCourse.get(course);
      for (const node of nodes) {
        if (page.skip.includes(node.item.id)) continue;
        const root = node.item.id === 0 || node.item.id === page.root;
        const top = chapter === null && !root ? node.item.id : chapter;
        const trail = !root && node.item.caption ? [...captions, node.item.caption] : captions;
        if (node.subItems && node.subItems.length) leafLessons(course, node.subItems, top, out, trail);
        else if (!mates.has(course) || mates.get(course).includes(node.item.id)) {
          const counts = node.tasksCount || {};
          out.push({ course, lesson: node.item.id, chapter: top, solved: strictCourses.includes(course) ? counts.solved : counts.solved || 0,
            total: counts.total || 0, theme: trail.join(' › ') });
        }
      }
      return out;
    };
    const totals = {};
    const courseLeaves = async course => {
      const leaves = leafLessons(course, await courseItems(course), null, []);
      const page = byCourse.get(course);
      if (!page.field) return leaves;
      const selected = page.strict ? leaves : leaves.filter(leaf => page.chapters.includes(leaf.chapter));
      if (selected.length !== page.lessons || new Set(selected.map(leaf => leaf.lesson)).size !== selected.length ||
          !page.chapters.every(id => selected.some(leaf => leaf.chapter === id)) ||
          selected.some(leaf => !page.chapters.includes(leaf.chapter) || !Number.isInteger(leaf.lesson) ||
            leaf.lesson < page.first || leaf.lesson > page.last ||
            !Number.isInteger(leaf.total) || leaf.total <= 0 || !Number.isInteger(leaf.solved) || leaf.solved < 0 || leaf.solved > leaf.total)) {
        throw new Error(`incomplete course ${course} lesson tree`);
      }
      if (page.kind === 'chapters') totals[course] = Object.fromEntries(selected.map(leaf => [`${course}/${leaf.lesson}`, leaf.total]));
      return selected;
    };
    const taskLists = new Map();
    const taskList = async (course, lesson) => {
      const key = `${course}/${lesson}`;
      if (!taskLists.has(key)) {
        const { taskList } = await fetchTask(course, lesson, -1, true);
        if ((separateCourses.includes(course) || (!FULL && !MISSES.length && mates.has(course))) && !Array.isArray(taskList)) throw new Error(`task list missing: ${key}`);
        taskLists.set(key, taskList || []);
      }
      return taskLists.get(key);
    };
    const strictSolved = new Map(strictCourses.map(course => [course, new Set()]));
    const lessonTasks = async leaf => {
      const list = await taskList(leaf.course, leaf.lesson);
      if (separateCourses.includes(leaf.course)) {
        const solved = list.filter(task => task.isSolved);
        if (list.length !== leaf.total || solved.length !== leaf.solved ||
            new Set(list.map(task => Number(task.id))).size !== list.length ||
            solved.some(task => task.id == null || task.progress == null ||
              !Number.isInteger(Number(task.id)) || !Number.isFinite(Number(task.progress)))) {
          throw new Error(`incomplete task list: ${leaf.course}/${leaf.lesson}`);
        }
        const ids = strictSolved.get(leaf.course);
        if (ids) {
          for (const task of solved) {
            const id = Number(task.id);
            if (ids.has(id)) throw new Error(`duplicate course ${leaf.course} task: ${id}`);
            ids.add(id);
          }
        }
      }
      return list;
    };
    const taskRecords = new Map();
    const taskRecord = async (course, lesson, id) => {
      const key = `${course}/${id}`;
      if (!taskRecords.has(key)) {
        const data = await fetchTask(course, lesson, id, false);
        const doc = new DOMParser().parseFromString(data.task.content, 'text/xml');
        const line = doc.querySelector('record > line');
        if (!line && (separateCourses.includes(course) || (!FULL && !MISSES.length && mates.has(course)))) throw new Error(`task line missing: ${key}`);
        const moves = [];
        const refutations = [];
        for (const node of line ? Array.from(line.children) : []) {
          if (node.tagName === 'move') moves.push(node.getAttribute('m'));
          if (node.tagName !== 'line') continue;
          const replies = Array.from(node.children).filter(child => child.tagName === 'move');
          const kind = replies.length ? replies[0].querySelector('movekind') : null;
          if (!kind || kind.getAttribute('kind') !== 'refutation') continue;
          const value = replies[0].querySelector('CVal0');
          const centipawns = value ? parseInt(value.getAttribute('val'), 10) : NaN;
          refutations.push([moves.length, Number.isNaN(centipawns) ? null : centipawns, replies.slice(0, REFUTATION_MOVES).map(move => move.getAttribute('m'))]);
        }
        taskRecords.set(key, { fen: line ? line.getAttribute('fen') : null, line: moves, refutations });
      }
      return taskRecords.get(key);
    };
    const mainLine = async (course, lesson, id) => {
      const moves = (await taskRecord(course, lesson, id)).line;
      return moves.length > LINE_MOVES ? [...moves.slice(0, LINE_MOVES), '…'] : moves;
    };
    const score = task => Math.round((Number(task.progress) || 0) * 100) / 100;
    const at = new Date().toISOString();
    const fields = counts => {
      const out = {};
      for (const { course, kind, field } of separate) {
        if (counts) out[field] = counts[course];
        out[field + 'Error'] = errors[course];
        if (kind === 'chapters') out[field + 'Totals'] = totals[course] ?? null;
      }
      return out;
    };
    if (FULL) {
      const lessons = {};
      for (const course of [...ALL_COURSES, ...separateCourses]) {
        const batch = {};
        try {
          for (const leaf of await courseLeaves(course)) {
            if (!leaf.solved && !separateCourses.includes(course)) continue;
            const solved = {};
            if (leaf.solved) {
              for (const task of await lessonTasks(leaf)) if (task.isSolved) solved[Number(task.id)] = score(task);
            }
            batch[`${course}/${leaf.lesson}`] = solved;
          }
          timeout(course);
          Object.assign(lessons, batch);
        } catch (e) {
          if (!separateCourses.includes(course)) throw e;
          errors[course] = String((e && e.message) || e);
        }
      }
      return JSON.stringify({ ok: true, full: true, at, lessons, ...fields() });
    }
    const themes = {};
    if (MISSES.length) {
      const captions = {};
      for (const course of ALL_COURSES) {
        for (const leaf of await courseLeaves(course)) captions[`${course}/${leaf.lesson}`] = leaf.theme;
      }
      const misses = [];
      const failed = [];
      const order = Array.from(MISSES.keys());
      order.sort((a, b) => separateCourses.indexOf(MISSES[a][0]) - separateCourses.indexOf(MISSES[b][0]));
      for (const index of order) {
        const [course, lesson, id] = MISSES[index];
        if (mates.has(course) && !(`${course}/${lesson}` in captions)) continue;
        try {
          if (separateCourses.includes(course)) {
            if (errors[course]) throw new Error(errors[course]);
            if (!pages.has(course)) {
              for (const leaf of await courseLeaves(course)) captions[`${course}/${leaf.lesson}`] = leaf.theme;
            }
            if (!(`${course}/${lesson}` in captions)) throw new Error(`unknown course ${course} lesson`);
          }
          misses[index] = { course, lesson, id, task: await taskRecord(course, lesson, id) };
          themes[`${course}/${lesson}`] = captions[`${course}/${lesson}`] || null;
        } catch (e) {
          const message = String((e && e.message) || e);
          failed.push([course, lesson, id, message]);
          if (separateCourses.includes(course)) errors[course] = message;
          else if (message.startsWith('fetchTask timeout')) break;
        }
      }
      for (const course of separateCourses) {
        if (!errors[course]) continue;
        for (const key of Object.keys(themes)) if (key.startsWith(`${course}/`)) delete themes[key];
        for (const miss of misses.filter(m => m.course === course)) failed.push([course, miss.lesson, miss.id, errors[course]]);
      }
      return JSON.stringify({ ok: true, at, misses: misses.filter(m => !errors[m.course]), failed, themes });
    }
    const fresh = [];
    const leaves = {};
    const readFresh = async (course, solves, captions) => {
      const seen = Object.entries(KNOWN).filter(([key]) => key.startsWith(`${course}/`));
      const known = new Set(seen.flatMap(([, ids]) => ids));
      const withRecords = byCourse.get(course).kind !== 'chapters' || seen.length > 0;
      leaves[course] = await courseLeaves(course);
      for (const leaf of leaves[course]) {
        if (leaf.solved === (KNOWN[`${course}/${leaf.lesson}`] || []).length) continue;
        for (const task of await lessonTasks(leaf)) {
          const id = Number(task.id);
          if (!task.isSolved || known.has(id)) continue;
          const progress = score(task);
          const points = Number(task.totalPoints || NaN);
          const solve = { course, lesson: leaf.lesson, chapter: leaf.chapter, id, progress, points: Number.isFinite(points) ? points : null, line: withRecords && progress < 1 ? await mainLine(course, leaf.lesson, id) : null };
          if (withRecords && progress < DECK_SCORE) solve.task = await taskRecord(course, leaf.lesson, id);
          solves.push(solve);
          captions[`${course}/${leaf.lesson}`] = leaf.theme;
        }
      }
    };
    for (const course of COURSES) await readFresh(course, fresh, themes);
    let mate = null;
    if (mateError === null) {
      const before = Date.now();
      const counts = {};
      const solves = [];
      const captions = {};
      try {
        for (const [course, lessons] of mates) {
          await readFresh(course, solves, captions);
          for (const leaf of leaves[course]) counts[`${course}/${leaf.lesson}`] = [leaf.solved, leaf.total];
          for (const lesson of lessons) {
            if (!counts[`${course}/${lesson}`]) throw new Error(`lesson missing: ${course}/${lesson}`);
          }
        }
        mate = counts;
        for (const solve of solves) fresh.push(solve);
        Object.assign(themes, captions);
      } catch (e) {
        mateError = String((e && e.message) || e);
      }
      mateTime += Date.now() - before;
    }
    const ranges = [];
    const lessonStats = {};
    for (const range of RANGES) {
      const list = await taskList(range.course, range.lesson);
      const tasks = [];
      for (let pos = range.from; pos <= Math.min(range.to, list.length); pos++) {
        const task = list[pos - 1];
        const id = Number(task.id);
        const progress = score(task);
        tasks.push([pos, id, !!task.isSolved, progress, range.lines && task.isSolved && progress < 1 ? await mainLine(range.course, range.lesson, id) : null]);
      }
      ranges.push({ course: range.course, lesson: range.lesson, from: range.from, to: range.to, tasks });
      const solved = list.filter(task => task.isSolved);
      const average = solved.length ? solved.reduce((sum, task) => sum + score(task), 0) / solved.length : 0;
      lessonStats[`${range.course}/${range.lesson}`] = [solved.length, Math.round(average * 100) / 100];
    }
    const overBudget = () => Date.now() - started - mateTime > POOL_BUDGET_MS;
    const countNew = (tasks, counts = {}) => {
      for (const task of tasks) {
        const points = Number(task.totalPoints ?? NaN);
        if (task.isSolved || !Number.isFinite(points)) continue;
        const band = Math.floor(points / POOL_BAND) * POOL_BAND;
        counts[band] = (counts[band] || 0) + 1;
      }
      return counts;
    };
    const scans = {};
    scans[topicsPage.scan] = null;
    scans[topicsPage.scan + 'Error'] = null;
    try {
      const counts = {};
      const chapters = {};
      let lessons = 0;
      for (const leaf of leaves[topicsPage.course]) {
        const chapter = chapters[leaf.chapter] ||= {};
        if (leaf.total && leaf.solved >= leaf.total) continue;
        if (overBudget()) throw new Error(`pool count stopped after ${POOL_BUDGET_MS / 1000} s`);
        const list = await taskList(topicsPage.course, leaf.lesson);
        countNew(list, counts);
        countNew(list, chapter);
        lessons += 1;
      }
      scans[topicsPage.scan] = { new: counts, lessons, chapters };
    } catch (e) {
      scans[topicsPage.scan + 'Error'] = String((e && e.message) || e);
    }
    const reusable = (entry, leaf, inventory) => {
      if (!entry || entry.solved !== leaf.solved || !entry.new) return false;
      if (!inventory) return true;
      return entry.total === leaf.total && typeof entry.new === 'object' && !Array.isArray(entry.new) &&
        Object.entries(entry.new).every(([band, count]) => /^-?\d+$/.test(band) &&
          Number(band) % POOL_BAND === 0 && Number.isInteger(count) && count >= 0);
    };
    const countBands = async (page, pool) => {
      const { course, cache } = page;
      const inventory = page.kind === 'band';
      if (inventory) courseDeadline = Math.min(Date.now() + POOL_BUDGET_MS, stopAt);
      try {
        const pending = [];
        for (const leaf of leaves[course]) {
          const { lesson, chapter, solved, total } = leaf;
          if (!inventory && !page.chapters.includes(chapter)) continue;
          const entry = { chapter, solved, total, new: null };
          pool.lessons[lesson] = entry;
          const list = taskLists.get(`${course}/${lesson}`);
          const cached = cache[lesson];
          if (solved >= total) entry.new = {};
          else if (list) entry.new = countNew(list);
          else if (reusable(cached, leaf, inventory)) entry.new = cached.new;
          else pending.push(leaf);
        }
        for (const leaf of pending) {
          if (inventory ? remaining() <= 0 : overBudget()) break;
          pool.lessons[leaf.lesson].new = countNew(await lessonTasks(leaf));
        }
        return null;
      } catch (e) {
        if (inventory && remaining() <= 0) return null;
        return String((e && e.message) || e);
      }
    };
    const themePool = scans[themesPage.scan] = { chapters: themesPage.chapters, lessons: {} };
    scans[themesPage.scan + 'Error'] = await countBands(themesPage, themePool);
    const counts = Object.fromEntries(separateCourses.map(course => [course, null]));
    for (const course of separateCourses) {
      try {
        const solves = [];
        const captions = {};
        await readFresh(course, solves, captions);
        timeout(course);
        counts[course] = Object.fromEntries(leaves[course].map(leaf => [`${course}/${leaf.lesson}`, leaf.solved]));
        fresh.push(...solves);
        Object.assign(themes, captions);
      } catch (e) {
        errors[course] = String((e && e.message) || e);
      }
    }
    for (const page of separate) {
      if (page.kind !== 'band') continue;
      const pool = scans[page.scan] = { lessons: {} };
      scans[page.scan + 'Error'] = errors[page.course] || await countBands(page, pool);
    }
    return JSON.stringify({ ok: true, at, mate, mateError, ...fields(counts),
      new: fresh, ranges, lessonStats, themes, ...scans });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
  }
})()
