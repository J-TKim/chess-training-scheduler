(async () => {
  const FULL = false;
  const KNOWN = {};
  const RANGES = [];
  const MISSES = [];
  if (!MISSES.length) return JSON.stringify({ ok: true, misses: [], failed: [], themes: {} });
  const DECK_SCORE = 0.7;
  const ATTACK_CHAPTERS = [];
  const ATTACK_CACHE = {};
  const POOL_COURSE = 98;
  const ATTACK_COURSE = 24;
  const COURSES = [ATTACK_COURSE, POOL_COURSE];
  const ALL_ATTACK = {"course": 26, "chapters": [1, 18, 30, 39, 50, 69], "lessons": 64};
  const MATE_LESSONS = new Map([[42, [85, 86, 87, 88, 89, 90, 91]], [104, [3, 4, 5, 6, 7]], [9, [3, 4, 5, 6]]]);
  const ALL_COURSES = [...COURSES, ...MATE_LESSONS.keys()];
  const SKIPPED_SUBTREES = { 98: [59] };
  const POOL_BAND = 10;
  const POOL_BUDGET_MS = 25000;
  const TIMEOUT_MS = 15000;
  const LINE_MOVES = 3;
  const REFUTATION_MOVES = 4;
  const started = Date.now();
  try {
    let attackDeadline;
    const remaining = () => attackDeadline - Date.now();
    const timeout = course => {
      if (course !== ALL_ATTACK.course) return TIMEOUT_MS;
      const left = remaining();
      if (left <= 0) throw new Error('course 26 read budget exhausted');
      return Math.min(TIMEOUT_MS, left);
    };
    const pages = new Map();
    const coursePage = async course => {
      if (!pages.has(course)) {
        const options = { credentials: 'same-origin' };
        if (course === ALL_ATTACK.course) {
          attackDeadline = Date.now() + POOL_BUDGET_MS;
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
    let allAttackError = null;
    for (const course of ALL_COURSES) {
      const before = Date.now();
      try {
        if ((await coursePage(course)).access === false) locked.push(course);
      } catch (e) {
        if (FULL || MISSES.length || !MATE_LESSONS.has(course)) throw e;
        if (mateError === null) mateError = String((e && e.message) || e);
      }
      if (MATE_LESSONS.has(course)) mateTime += Date.now() - before;
    }
    if (locked.length) return JSON.stringify({ ok: false, reason: 'signed out', error: `signed out: isFullCourseAccess is false on course ${locked.join(', ')}` });
    const vm = Array.from(document.querySelectorAll('[data-bind]'))
      .map(el => { try { return ko.contextFor(el).$root; } catch (e) { return null; } })
      .find(root => root && typeof root.loadLesson === 'function');
    if (!vm) throw new Error('Chess King view model not found; open https://learn.chessking.com/learning/course/98/tasks');
    const fetchTask = (course, lesson, task, listOnly) => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`fetchTask timeout ${course}/${lesson}/${task}`)), timeout(course));
      try {
        vm.tC.fetchTask(course, lesson, task, 'practice', listOnly, data => {
          clearTimeout(timer);
          if (course === ALL_ATTACK.course && remaining() <= 0) reject(new Error('course 26 read budget exhausted'));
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
      for (const node of nodes) {
        if ((SKIPPED_SUBTREES[course] || []).includes(node.item.id)) continue;
        const top = chapter === null && node.item.id !== 0 ? node.item.id : chapter;
        const trail = node.item.id !== 0 && node.item.caption ? [...captions, node.item.caption] : captions;
        if (node.subItems && node.subItems.length) leafLessons(course, node.subItems, top, out, trail);
        else if (!MATE_LESSONS.has(course) || MATE_LESSONS.get(course).includes(node.item.id)) {
          out.push({ course, lesson: node.item.id, chapter: top, solved: (node.tasksCount || {}).solved || 0, total: (node.tasksCount || {}).total || 0, theme: trail.join(' › ') });
        }
      }
      return out;
    };
    const courseLeaves = async course => {
      const leaves = leafLessons(course, await courseItems(course), null, []);
      if (course !== ALL_ATTACK.course) return leaves;
      const selected = leaves.filter(leaf => ALL_ATTACK.chapters.includes(leaf.chapter));
      if (selected.length !== ALL_ATTACK.lessons || new Set(selected.map(leaf => leaf.lesson)).size !== selected.length ||
          !ALL_ATTACK.chapters.every(id => selected.some(leaf => leaf.chapter === id)) ||
          selected.some(leaf => leaf.lesson < 2 || leaf.lesson > 77 || !leaf.total || leaf.solved > leaf.total)) {
        throw new Error('incomplete course 26 lesson tree');
      }
      return selected;
    };
    const taskLists = new Map();
    const taskList = async (course, lesson) => {
      const key = `${course}/${lesson}`;
      if (!taskLists.has(key)) {
        const { taskList } = await fetchTask(course, lesson, -1, true);
        if ((course === ALL_ATTACK.course || (!FULL && !MISSES.length && MATE_LESSONS.has(course))) && !Array.isArray(taskList)) throw new Error(`task list missing: ${key}`);
        taskLists.set(key, taskList || []);
      }
      return taskLists.get(key);
    };
    const lessonTasks = async leaf => {
      const list = await taskList(leaf.course, leaf.lesson);
      if (leaf.course === ALL_ATTACK.course) {
        const solved = list.filter(task => task.isSolved);
        if (list.length !== leaf.total || solved.length !== leaf.solved ||
            new Set(list.map(task => Number(task.id))).size !== list.length ||
            solved.some(task => !Number.isInteger(Number(task.id)) || !Number.isFinite(Number(task.progress)))) {
          throw new Error(`incomplete task list: ${leaf.course}/${leaf.lesson}`);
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
        if (!line && (course === ALL_ATTACK.course || (!FULL && !MISSES.length && MATE_LESSONS.has(course)))) throw new Error(`task line missing: ${key}`);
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
    if (FULL) {
      const lessons = {};
      for (const course of [...ALL_COURSES, ALL_ATTACK.course]) {
        const batch = {};
        try {
          for (const leaf of await courseLeaves(course)) {
            if (!leaf.solved && course !== ALL_ATTACK.course) continue;
            const solved = {};
            if (leaf.solved) {
              for (const task of await lessonTasks(leaf)) if (task.isSolved) solved[Number(task.id)] = score(task);
            }
            batch[`${course}/${leaf.lesson}`] = solved;
          }
          timeout(course);
          Object.assign(lessons, batch);
        } catch (e) {
          if (course !== ALL_ATTACK.course) throw e;
          allAttackError = String((e && e.message) || e);
        }
      }
      return JSON.stringify({ ok: true, full: true, at, lessons, allAttackError });
    }
    const themes = {};
    if (MISSES.length) {
      const captions = {};
      for (const course of ALL_COURSES) {
        for (const leaf of await courseLeaves(course)) captions[`${course}/${leaf.lesson}`] = leaf.theme;
      }
      const misses = [];
      const failed = [];
      const other = [], attack = [];
      MISSES.forEach(([course], index) => (course === ALL_ATTACK.course ? attack : other).push(index));
      for (const index of [...other, ...attack]) {
        const [course, lesson, id] = MISSES[index];
        if (MATE_LESSONS.has(course) && !(`${course}/${lesson}` in captions)) continue;
        try {
          if (course === ALL_ATTACK.course) {
            if (allAttackError) throw new Error(allAttackError);
            if (!pages.has(course)) {
              for (const leaf of await courseLeaves(course)) captions[`${course}/${leaf.lesson}`] = leaf.theme;
            }
            if (!(`${course}/${lesson}` in captions)) throw new Error('unknown course 26 lesson');
          }
          misses[index] = { course, lesson, id, task: await taskRecord(course, lesson, id) };
          themes[`${course}/${lesson}`] = captions[`${course}/${lesson}`] || null;
        } catch (e) {
          const message = String((e && e.message) || e);
          failed.push([course, lesson, id, message]);
          if (course === ALL_ATTACK.course) allAttackError = message;
          else if (message.startsWith('fetchTask timeout')) break;
        }
      }
      if (allAttackError) {
        for (const key of Object.keys(themes)) if (key.startsWith(`${ALL_ATTACK.course}/`)) delete themes[key];
        for (const miss of misses.filter(m => m.course === ALL_ATTACK.course)) failed.push([miss.course, miss.lesson, miss.id, allAttackError]);
      }
      return JSON.stringify({ ok: true, at, misses: misses.filter(m => !allAttackError || m.course !== ALL_ATTACK.course), failed, themes });
    }
    const fresh = [];
    const leaves = {};
    const readFresh = async (course, solves, captions) => {
      const known = new Set(Object.entries(KNOWN).filter(([key]) => key.startsWith(`${course}/`)).flatMap(([, ids]) => ids));
      leaves[course] = await courseLeaves(course);
      for (const leaf of leaves[course]) {
        if (leaf.solved === (KNOWN[`${course}/${leaf.lesson}`] || []).length) continue;
        for (const task of await lessonTasks(leaf)) {
          const id = Number(task.id);
          if (!task.isSolved || known.has(id)) continue;
          const progress = score(task);
          const points = Number(task.totalPoints || NaN);
          const solve = { course, lesson: leaf.lesson, chapter: leaf.chapter, id, progress, points: Number.isFinite(points) ? points : null, line: progress < 1 ? await mainLine(course, leaf.lesson, id) : null };
          if (progress < DECK_SCORE) solve.task = await taskRecord(course, leaf.lesson, id);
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
        for (const [course, lessons] of MATE_LESSONS) {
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
        const points = Number(task.totalPoints);
        if (task.isSolved || !Number.isFinite(points)) continue;
        const band = Math.floor(points / POOL_BAND) * POOL_BAND;
        counts[band] = (counts[band] || 0) + 1;
      }
      return counts;
    };
    let pool = null;
    let poolError = null;
    try {
      const counts = {};
      const chapters = {};
      let lessons = 0;
      for (const leaf of leaves[POOL_COURSE]) {
        const chapter = chapters[leaf.chapter] ||= {};
        if (leaf.total && leaf.solved >= leaf.total) continue;
        if (overBudget()) throw new Error(`pool count stopped after ${POOL_BUDGET_MS / 1000} s`);
        const list = await taskList(POOL_COURSE, leaf.lesson);
        countNew(list, counts);
        countNew(list, chapter);
        lessons += 1;
      }
      pool = { new: counts, lessons, chapters };
    } catch (e) {
      poolError = String((e && e.message) || e);
    }
    const attackPool = { chapters: ATTACK_CHAPTERS, lessons: {} };
    let attackPoolError = null;
    try {
      const pending = [];
      for (const { course, lesson, chapter, solved, total } of leaves[ATTACK_COURSE]) {
        if (!ATTACK_CHAPTERS.includes(chapter)) continue;
        const entry = { chapter, solved, total, new: null };
        attackPool.lessons[lesson] = entry;
        const list = taskLists.get(`${course}/${lesson}`);
        const cached = ATTACK_CACHE[lesson];
        if (solved >= total) entry.new = {};
        else if (list) entry.new = countNew(list);
        else if (cached && cached.solved === solved && cached.new) entry.new = cached.new;
        else pending.push(lesson);
      }
      for (const lesson of pending) {
        if (overBudget()) break;
        attackPool.lessons[lesson].new = countNew(await taskList(ATTACK_COURSE, lesson));
      }
    } catch (e) {
      attackPoolError = String((e && e.message) || e);
    }
    let allAttack = null;
    try {
      const solves = [];
      const captions = {};
      await readFresh(ALL_ATTACK.course, solves, captions);
      timeout(ALL_ATTACK.course);
      allAttack = Object.fromEntries(leaves[ALL_ATTACK.course].map(leaf => [`${leaf.course}/${leaf.lesson}`, leaf.solved]));
      fresh.push(...solves);
      Object.assign(themes, captions);
    } catch (e) {
      allAttackError = String((e && e.message) || e);
    }
    return JSON.stringify({ ok: true, at, mate, mateError, allAttack, allAttackError, new: fresh, ranges, lessonStats, themes, pool, poolError, attackPool, attackPoolError });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
  }
})()
