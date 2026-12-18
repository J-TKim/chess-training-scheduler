import argparse
import contextlib
import datetime
import fcntl
import functools
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from add_days import (
    BASE,
    CK_CARRY,
    LOG_PATH,
    PLAN_PATH,
    SLOTS_PATH,
    STATE_PATH,
    TEMPLATE_BY_WEEKDAY,
    add_items,
    build_day,
    chess_lists,
    expand,
    horizon,
    is_placeholder,
    load_json,
    log,
    missing_days,
    next_from_queue,
    run_reminders,
    save_json,
    settings,
    take_carry,
    to_row,
)

CK_RESULT_PATH = os.path.join(BASE, "ck_result.json")
DELETED_DIR = os.path.join(BASE, "deleted")
BACKUP_FIELDS = ("date", "title", "notes", "list")
CK_SNAPSHOT_PATH = os.path.join(BASE, "ck_snapshot.json")
CK_SNIPPET_PATH = os.path.join(BASE, "out", "ck_snippet.js")
CK_MISSES_SNIPPET_PATH = os.path.join(BASE, "out", "ck_misses_snippet.js")
CK_ATTEMPTS_PATH = os.path.join(BASE, "ck_attempts.json")
CK_MISSES_PATH = os.path.join(BASE, "ck_misses.json")
EXTERNAL_CARDS_PATH = os.path.join(
    os.path.expanduser(os.environ.get("CHESS_DATA_DIR") or "~/Library/Application Support/Chess Coach Board/data"),
    "puzzles", "external.jsonl",
)
STUDY_LOG_PATH = os.path.join(BASE, "study_log.json")
HEALTH_PATH = os.path.join(BASE, "batch_health.json")
CATCHUP_PENDING_PATH = os.path.join(BASE, "catchup_pending.jsonl")
LATE_HOURS = 2
NO_SLOT = 1_000_000
SLOT_RETENTION_DAYS = 30
LEGACY_SETTINGS = {
    "KST": "timezone",
    "DAY_START_HOUR": "day_start",
    "CLOCK_CHECKPOINTS": "checkpoints",
    "CLOCK_TIME_CONTROL": "time_control",
    "CHESS_COM_USER": "user",
}

ARCHIVE_URL = "https://api.chess.com/pub/player/{user}/games/{year}/{month:02d}"
USER_AGENT = "chess-training-reminders/1.0"
GAME_TEXTS = ("@game", "@game3")
COLOUR_NAMES = {"white": "White", "black": "Black"}
DRAW_RESULTS = {"agreed", "repetition", "stalemate", "insufficient", "timevsinsufficient", "50move"}
RESULT_REASONS = {
    "checkmated": "checkmate",
    "resigned": "resignation",
    "timeout": "timeout",
    "abandoned": "abandonment",
    "agreed": "agreement",
    "repetition": "repetition",
    "stalemate": "stalemate",
    "insufficient": "insufficient material",
    "timevsinsufficient": "insufficient material",
    "50move": "50-move rule",
}

ATTACK_COURSE = 24
ATTACK_CHAPTERS = {1, 51, 69, 80, 90, 109}
ALL_ATTACK_COURSE = 26
ALL_ATTACK_CHAPTERS = (1, 18, 30, 39, 50, 69)
ALL_ATTACK_LESSONS = 64
ALL_ATTACK_INSTRUCTION = "Elementary Chess Tactics 2 → Test → tick all chapters"
DEFENSE_COURSE = 98
DEFENSE_LEVEL_LESSONS = {1: 52, 2: 53, 3: 57, 4: 58}
MATE_DEFENSE_LESSONS = {42: [85, 86, 87, 88, 89, 90, 91], 104: [3, 4, 5, 6, 7], 9: [3, 4, 5, 6]}
COUNT_POOL_ORDER = ("attack", "defense", "any")
UPCOMING_POOL_ORDER = ("attack", "defense")
DEFAULT_ROUND_SIZE = 10
CLEAN_SCORE = 1.0
MISS_SCORE = 0.6
DECK_SCORE = 0.7
MISS_BATCH = 25
LOOKBACK_DAYS = 14
BY_HAND_MARK = "(ticked by hand)"
NOTHING_FOUND = "nothing found in the records"

NOTHING_TO_CLOSE = "games: no unclosed day to check"
RERUN = "then rerun the overnight close"
LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$")
LOCK_SKIPPED = re.compile(r"^(ck-now|apply_plan|plan_week|save_stats): ingest lock held > 12 min \(waited \d+s\), skipped$")
HEALTH_RULES = (
    (
        re.compile(r"^close_day apply: ingest lock held > 12 min \(waited \d+s\), continuing$"),
        "Ingest lock",
        "{0}. Check the Games notes for overlapping writes.",
    ),
    (LOCK_SKIPPED, "Ingest lock", "{0}. The next run will catch up."),
    (
        re.compile(r"^ck: skipped \((.*signed out.*)\), Chess King", re.I),
        "Chess King signed out",
        "Sign in to Chess King in your browser, " + RERUN,
    ),
    (
        re.compile(r"^ck: skipped \((.*(?:sign[ -]?in|log[ -]?in).*)\), Chess King", re.I),
        "Chess King sign-in",
        "Sign in to learn.chessking.com in your browser, " + RERUN,
    ),
    (
        re.compile(r"^ck: skipped \((.*(?:timeout|hidden|background).*)\), Chess King", re.I),
        "Chess King readout",
        "Keep the Chess King tab visible, " + RERUN + " ({1})",
    ),
    (
        re.compile(r"^ck: skipped \((ck_snapshot\.json missing)\)"),
        "Chess King snapshot",
        "Rebuild the snapshot: prepare --full, run the snippet, then snapshot <json>",
    ),
    (re.compile(r"^ck: skipped \((.*)\), Chess King"), "Chess King readout", "Rerun the overnight close ({1})"),
    (
        re.compile(r"^ck-attack: not read \((.*)\)$"),
        "Chess King course 26",
        "The next close will retry Elementary Chess Tactics 2 ({1})",
    ),
    (
        re.compile(r"^ck-mate: not read \((.*)\)$"),
        "Chess King mate lessons",
        "Tick the mate item by hand if done, or rerun the overnight close ({1})",
    ),
    (
        re.compile(r"^ck-mate: not seeded, (absorbed \d+)$"),
        "Chess King mate seed",
        "Settle the mate item of the closing day by hand; the mate lessons were not seeded before this run ({1})",
    ),
    (
        re.compile(r"^ck-deck: failed \((.*)\)$"),
        "Chess King deck",
        "Check write access to the board's puzzles folder and rerun ck-deck ({1})",
    ),
    (
        re.compile(r"^ck-deck: [^,]+, (?:\d+ skipped, )?(\d+ missing on the board: .+)$"),
        "Chess King deck",
        "Check the Chess Coach Board deck and rerun ck-deck ({1})",
    ),
    (
        re.compile(r"^games: (\S+) has (\d+) rapid game\(s\) with no item: (.*)$"),
        "Rapid game without an item",
        "Add an extra game item for {1} and note its result: {3}",
    ),
    (re.compile(r"^games: skipped"), "Chess.com games", "The next overnight close checks again; rerun it to check now"),
    (
        re.compile(r"^Stats snapshot: fetch failed \((.+)\), using (\d{4}-\d{2}-\d{2}\.json) \(((?:1[4-9]|[2-9]\d|\d{3,}) days old)\)$"),
        "Stats snapshot",
        "not refreshed ({1}); still using {2}, {3}",
    ),
    (
        re.compile(r"^Stats snapshot: fetch failed \((.+)\), no snapshot found$"),
        "Stats snapshot",
        "not refreshed ({1}); no snapshot found",
    ),
    (
        re.compile(r"^catchup: (\S+ \S+): ((?:skipped|failed): .+)$"),
        "Rapid game note",
        "Check the Games note for {1} ({2})",
    ),
    (
        re.compile(r"^ingest: claude-session offset (\d+) game ([A-Za-z0-9]+) ([a-z_]+) exit (-?\d+) paused$"),
        "Rapid ingest",
        "claude-session offset {1} paused, game {2}, {3} exit {4}. Fix the failure and run ingest.py --resume {1}",
    ),
    (
        re.compile(r"^puzzles: (\S+) unavailable \((?!not on the board yet\)$)(.*)\)$"),
        "Board puzzle answers",
        "Tick yesterday's board puzzle items by hand if done; the board's {1} answers could not be read ({2})",
    ),
    (
        re.compile(r"^topup: no plan file in (.*)$"),
        "Chess King top-ups",
        "No weekly plan to borrow weights from in {1}: run plan_week.py, then apply_plan.py --apply",
    ),
    (
        re.compile(r"^apply_plan: placements did not settle after (\d+ pass(?:es)?)$"),
        "Planner did not settle",
        "Check tonight's apply_plan output and fix the affected rounds by hand (stopped after {1})",
    ),
    (
        re.compile(r"^ck-pool: no New-task counts in the readout \((.*)\)$"),
        "Chess King mixed pool readout",
        "Run the Chess King readout again to refresh the mixed pool ({1})",
    ),
    (
        re.compile(r"^ck-pool: no attack counts in the readout \((.*)\)$"),
        "Chess King attack pool readout",
        "Run the Chess King readout again to refresh the attack pool ({1})",
    ),
    (
        re.compile(r"^(?:attack|mixed) pool: (re-band did not settle for \d+ round\(s\); kept: .*)$"),
        "Re-band did not settle",
        "Review the held rounds at the weekly check; a 0-New round can't be played as written ({1})",
    ),
    (
        re.compile(r"^attack pool: (.*)$"),
        "Chess King attack pool",
        "Review the affected attack rounds at the weekly check ({1})",
    ),
    (
        re.compile(r"^mixed pool: (.*)$"),
        "Chess King mixed pool low",
        "The mixed-defense pool needs attention: {1}. Mixed rounds fall back to the other topic or to All topics; choosing another source is a decision for the weekly check",
    ),
    (
        re.compile(r"^defense: (Defending From Mate is used up after Level 4; .*)$"),
        "Chess King defense used up",
        "{1}. Defense slots take mixed defense rounds; choosing another defense source is a decision for the weekly check",
    ),
    (
        re.compile(r"^shift: course order: (.*)$"),
        "Course order",
        "Put the chapters back in order by hand ({1})",
    ),
    (re.compile(r"^close_day apply error: (.*)$"), "Close script error", "Check run.log ({1})"),
)
WEEKLY_HEALTH_STEPS = {step for _, step, fix in HEALTH_RULES if "weekly check" in fix}

BLOCK_BREAK = re.compile(r"\n\n(?=\[)")
URL = re.compile(r"https?://\S+")
CHAPTER = re.compile(r"^(.+?) · (\d+)\. ")

UV = os.path.expanduser(os.environ.get("UV") or "uv")
ANALYSIS_PROJECT = os.path.expanduser(os.environ.get("ANALYSIS_PROJECT") or os.path.join(os.path.dirname(BASE), "chess-coach-board"))
INSIGHTS_DIR = os.path.expanduser(os.environ.get("CHESS_INSIGHTS_DIR") or os.path.join(os.path.dirname(BASE), "chess-insights"))
INSIGHTS_HOME = os.path.expanduser(os.environ.get("CHESS_INSIGHTS_HOME") or INSIGHTS_DIR)
INGEST_PATH = os.path.join(INSIGHTS_HOME, "data", "ingest.json")
LOCK_TIMEOUT = 12 * 60
EVENTS_BIN = os.path.expanduser(os.environ.get("CHESS_EVENTS_BIN") or "chess-events")
POLL_COMMAND = (EVENTS_BIN, "poll", "claude-session", "--topic", "chesscom.games")
INGEST_COMMAND = (UV, "run", "--project", ANALYSIS_PROJECT, "python", "ingest.py")
INGEST_PATTERN = r"(^|[ /])[Pp]ython[0-9.]* +(-[BIu]+ +)*([^ ]*/)?ingest[.]py( |$)"
EXPLAIN_COMMAND = (UV, "run", "--project", ANALYSIS_PROJECT, "python", "-m", "server.insights", "explain", "--batch")
EXPLAIN_TIMEOUT = 20
FEN_SIDES = {"w": "white", "b": "black"}
ATTEMPTS_COMMAND = (UV, "run", "--project", ANALYSIS_PROJECT, "python", "-m", "server.insights", "attempts", "--mode")
ATTEMPTS_TIMEOUT = 60
NOT_ON_BOARD = "not on the board yet"
PLANS_DIR = os.path.join(INSIGHTS_HOME, "data", "plans")
BAND_STEP = 10
EXTRA_NOTE = "Extra round: solved on {day} beyond the plan."
NO_BAND = "No difficulty band: the Chess King readout had no points for these tasks."
BOARD_TEXT = "@board_drills"
THREAT_TEXT = "@threat_quiz"
WEEKLY_TEXT = "@weekly_check"
SAFETY_TEXT = "@safety_check"
MATE_DEFENSE_TEXT = "@ck_mate_defense"
DECK_TEXT = "@mistake_deck"
CK_BOARD_PREFIX = "external:ck-"
SCAN_TEXT = "@forcing_scan"
ENDGAME_TEXT = "@endgames"
LINES_TEXT = "@line_vision"
QUIZ_GOAL = 10
QUIZ_SIDES = {
    "threat": "threat", "none": "no threat", "free": "free piece",
    "unsafe": "unsafe", "safe": "safe",
    "tactic": "tactic", "no_tactic": "no tactic",
    "win": "win", "draw": "draw",
    "hanging": "hanging piece", "reply": "best move",
}
MISSED_LISTED = 3
THREAT_KINDS = {"mate": "mate", "fork": "fork", "hanging": "takes", "capture": "takes", "attack": "attacks", "promotion": "promotes"}

PIECE_NAMES = {"K": "King", "Q": "Queen", "R": "Rook", "B": "Bishop", "N": "Knight"}
SAN_MOVE = re.compile(r"([KQRBN])?[a-h]?[1-8]?(x)?([a-h][1-8])(?:=([QRBN]))?")
CASTLING = {"O-O", "O-O-O", "0-0", "0-0-0"}

CK_SNIPPET = r"""(async () => {
  const FULL = __FULL__;
  const KNOWN = __KNOWN__;
  const RANGES = __RANGES__;
  const MISSES = __MISSES__;
  const DECK_SCORE = __DECK_SCORE__;
  const ATTACK_CHAPTERS = __ATTACK_CHAPTERS__;
  const ATTACK_CACHE = __ATTACK_CACHE__;
  const POOL_COURSE = 98;
  const ATTACK_COURSE = __ATTACK_COURSE__;
  const COURSES = [ATTACK_COURSE, POOL_COURSE];
  const ALL_ATTACK = __ALL_ATTACK__;
  const MATE_LESSONS = new Map(__MATE_DEFENSE_LESSONS__);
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
"""


def day_label(day):
    return f"{day.month}/{day.day}"


@functools.lru_cache(maxsize=None)
def plan_settings():
    return settings(load_json(PLAN_PATH, None))


def __getattr__(name):
    if name in LEGACY_SETTINGS:
        return plan_settings()[LEGACY_SETTINGS[name]]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def found(patterns, text):
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match
    return None


def block_marker(config, key, day, suffix=""):
    return f"[{config['write'][key]} · {day_label(day)}{suffix}]"


def with_block(notes, block):
    return f"{notes}\n\n{block}" if notes else block


def with_line(notes, line):
    return f"{notes}\n{line}" if notes else line


def natural_key(title):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", title)]


def stream_order(item):
    return item["day"], item["slot"], item["created"], natural_key(item["title"])


def load_items(lists):
    slots = load_json(SLOTS_PATH, {})
    items = []
    for row in run_reminders("show", *lists).splitlines():
        item_id, date, completed, title, notes, created, list_name, completed_at = (row.split("\t") + [""] * 7)[:8]
        items.append(
            {
                "id": item_id,
                "date": date,
                "day": datetime.date.fromisoformat(date) if date else None,
                "completed": completed == "1",
                "completed_at": completed_at,
                "title": title,
                "notes": notes.replace("\\n", "\n"),
                "created": created,
                "list": list_name,
                "slot": slots.get(item_id, NO_SLOT),
            }
        )
    return items


def load_close_items(lists):
    items = load_items(lists)
    for item in items:
        list_name = item["list"]
        if list_name not in lists:
            item_id = item["id"]
            raise ValueError(f"unexpected reminder list {list_name!r} for {item_id}")
    return items


def prune_slots(state, items, today):
    slots = load_json(SLOTS_PATH, {})
    present = {item["id"] for item in items}
    absent = state.setdefault("slots_absent", {})
    for item_id in list(slots):
        if item_id in present:
            absent.pop(item_id, None)
        elif (today - datetime.date.fromisoformat(absent.setdefault(item_id, today.isoformat()))).days >= SLOT_RETENTION_DAYS:
            del slots[item_id]
    for item_id in [item_id for item_id in absent if item_id not in slots]:
        del absent[item_id]
    save_json(SLOTS_PATH, slots)


def plan_update(ops, item, title=None, notes=None, completed=None, day=None):
    op = ops.setdefault(item["id"], {"id": item["id"]})
    if title is not None:
        op["newName"] = item["title"] = title
    if notes is not None:
        op["body"] = item["notes"] = notes
    if completed is not None:
        op["completed"] = item["completed"] = completed
    if day is not None:
        op["newDate"] = item["date"] = day.isoformat()
        item["day"] = day


def plan_delete(ops, items, item):
    ops[item["id"]] = {"id": item["id"], "delete": True}
    items.remove(item)


def new_backup_rows(existing, rows):
    seen = {line.rsplit("\t", 1)[1] for line in existing.decode("utf-8").splitlines() if line.count("\t") == 4}
    return "".join(f"{to_row(row)}\t{item_id}\n" for item_id, row in rows if item_id not in seen)


def backup_deletions(ops, original, daily_deletions, dry_run, puzzle_progress):
    groups = {}
    partial = 0
    for item_id, op in ops.items():
        if op.get("delete"):
            moved = item_id not in daily_deletions
            item = original[item_id]
            if not moved and item_id in puzzle_progress:
                item = dict(item, notes=with_block(item["notes"], puzzle_progress[item_id]))
                partial += 1
            row = tuple(item[field] for field in BACKUP_FIELDS)
            date = daily_deletions.get(item_id, item["date"])
            groups.setdefault((date, moved), []).append((item_id, row))
    report, daily_paths = [], []
    for (date, moved), rows in sorted(groups.items()):
        filename = f"{date}.moved.tsv" if moved else f"{date}.tsv"
        path = os.path.join(DELETED_DIR, filename)
        if dry_run:
            try:
                with open(path, "rb") as backup:
                    existing = backup.read()
            except FileNotFoundError:
                existing = b""
            content = new_backup_rows(existing, rows)
            if content:
                print(f"would append to {path}\n{content}", end="")
        else:
            os.makedirs(DELETED_DIR, exist_ok=True)
            with open(path, "a+b") as backup:
                backup.seek(0)
                existing = backup.read()
                content = new_backup_rows(existing, rows)
                if content:
                    if existing and not existing.endswith((b"\r", b"\n")):
                        backup.write(b"\n")
                    backup.write(content.encode("utf-8"))
                    backup.flush()
                os.fsync(backup.fileno())
        if moved:
            report.append(f"shift: backup {path} for {len(rows)} moved item(s)")
        else:
            daily_paths.append(path)
    detail = f" ({partial} partial)" if partial else ""
    report.append(f"deleted: {len(daily_deletions)} undone daily item(s){detail}, backup {', '.join(daily_paths)}"
                  if daily_paths else "deleted: none")
    return report


def load_snippet_result(path):
    result = load_json(path, None)
    return json.loads(result) if isinstance(result, str) else result


def move_text(san):
    move = re.sub(r"^\d+\.+\s*", "", san.strip()).rstrip("!?")
    bare = move.rstrip("+#")
    if bare in CASTLING:
        words = ["castles"]
    else:
        match = SAN_MOVE.match(bare)
        if not match:
            return move
        piece, capture, square, promotion = match.groups()
        words = [PIECE_NAMES.get(piece, "Pawn")] + (["takes"] if capture else []) + [square]
        if promotion:
            words.append(f"promotes to {PIECE_NAMES[promotion]}")
    if move.endswith("+"):
        words.append("check")
    if move.endswith("#"):
        words.append("mate")
    return f"{' '.join(words)} ({move})"


def line_text(line):
    return " → ".join(move_text(san) for san in line or [])


def side_to_move(fen):
    fields = fen.split()
    return FEN_SIDES.get(fields[1]) if len(fields) > 1 else None


def explain_answers(solves):
    wanted = [s for s in solves if s["progress"] < MISS_SCORE and s.get("line") and (s.get("task") or {}).get("fen")]
    if not wanted:
        return []
    batch = [
        {"id": s["id"], "fen": s["task"]["fen"], "moves": [san for san in s["line"] if san != "…"], "player": side_to_move(s["task"]["fen"])}
        for s in wanted
    ]
    try:
        done = subprocess.run(
            EXPLAIN_COMMAND, input=json.dumps(batch), capture_output=True, text=True, timeout=EXPLAIN_TIMEOUT
        )
        answers = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return [f"ck: move explainer unavailable ({exc}), plain move names kept"]
    if not isinstance(answers, list) or len(answers) != len(batch):
        reason = done.stderr.strip().splitlines()[-1:] or [f"exit {done.returncode}"]
        return [f"ck: move explainer unavailable ({reason[0]}), plain move names kept"]
    for solve, answer in zip(wanted, answers):
        if isinstance(answer, dict) and answer.get("moves") and not answer.get("error"):
            text = " → ".join(move["text"] for move in answer["moves"])
            solve["explained"] = text + (" → …" if solve["line"][-1] == "…" else "")
    return []


def slot_names(slot):
    return [slot["name"]] + slot.get("aliases", [])


def game_titles(plan, day):
    template = plan["templates"][TEMPLATE_BY_WEEKDAY.get(day.weekday(), "weekday")]
    slots = [slot for slot in template if slot.get("body") in GAME_TEXTS]
    return {name: index for index, slot in enumerate(slots) for name in slot_names(slot)}


def game_items(items, games_list, day, url):
    return [
        item for item in items
        if item["day"] == day and item["list"] == games_list and url in item["notes"].splitlines()
    ]


def game_window(day, config):
    start = datetime.datetime(day.year, day.month, day.day, config["day_start"], tzinfo=config["timezone"])
    return start.timestamp(), (start + datetime.timedelta(days=1)).timestamp()


def unclosed_days(plan, state, items, today):
    if state.get("closed_through"):
        start = datetime.date.fromisoformat(state["closed_through"]) + datetime.timedelta(days=1)
    else:
        game_days = [
            i["day"] for i in items if i["day"] and i["day"] < today and i["title"] in game_titles(plan, i["day"])
        ]
        if not game_days:
            return []
        start = min(game_days)
    return [start + datetime.timedelta(days=n) for n in range((today - start).days)]


def archive_months(days, config):
    months = set()
    for day in days:
        for stamp in game_window(day, config):
            for zone in (datetime.timezone.utc, config["timezone"]):
                moment = datetime.datetime.fromtimestamp(stamp, zone)
                months.add((moment.year, moment.month))
    year, month = min(months)
    months.add((year - 1, 12) if month == 1 else (year, month - 1))
    return sorted(months)


def fetch_rapid_games(months, user):
    games = []
    for year, month in months:
        url = ARCHIVE_URL.format(user=user, year=year, month=month)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                games.extend(json.load(response).get("games", []))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
    rapid = [g for g in games if g.get("time_class") == "rapid" and g.get("rules") == "chess"]
    return sorted(rapid, key=lambda g: g["end_time"])


def my_side(game, user):
    return "white" if game["white"]["username"].lower() == user.lower() else "black"


def game_outcome(mine, theirs):
    if mine["result"] == "win":
        reason = RESULT_REASONS.get(theirs["result"], theirs["result"])
        return f"Win ({reason})" if theirs["result"] == "checkmated" else f"Win (opponent's {reason})"
    reason = RESULT_REASONS.get(mine["result"], mine["result"])
    return f"Draw ({reason})" if mine["result"] in DRAW_RESULTS else f"Loss ({reason})"


def clock_line(pgn, side, checkpoints, targeted):
    clocks = re.findall(r"\[%clk (\d+):(\d+):(\d+)", pgn)
    first = 0 if side == "white" else 1
    marks = []
    for move, minutes in checkpoints:
        index = 2 * (move - 1) + first
        if index < len(clocks):
            hours, mins, secs = (int(part) for part in clocks[index])
            target = f" (target {minutes} min)" if targeted else ""
            marks.append(f"move {move} {hours * 60 + mins}:{secs:02d}{target}")
    return "Clock " + " · ".join(marks) if marks else None


def game_block(game, previous, day, config):
    side = my_side(game, config["user"])
    other = "black" if side == "white" else "white"
    mine, theirs = game[side], game[other]
    rating = f"{mine['rating']}"
    if previous:
        before = previous[my_side(previous, config["user"])]["rating"]
        rating = f"{before} → {mine['rating']} ({mine['rating'] - before:+d})"
    pgn = game.get("pgn", "")
    headers = dict(re.findall(r'\[(\w+) "([^"]*)"\]', pgn))
    opening = headers.get("ECOUrl", "").rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
    targeted = (game.get("time_control") or headers.get("TimeControl")) == config["time_control"]
    accuracies = game.get("accuracies") or {}
    lines = [
        block_marker(config, "result", day, " auto-checked"),
        f"{game_outcome(mine, theirs)} · {COLOUR_NAMES[side]}",
        f"Rating {rating} · opponent {theirs['rating']}",
        f"Opening {opening}" if opening else None,
        clock_line(pgn, side, config["checkpoints"], targeted),
        f"Accuracy {accuracies[side]:.1f} (opponent {accuracies[other]:.1f})" if side in accuracies and other in accuracies else None,
        game["url"],
    ]
    return "\n".join(line for line in lines if line)


def check_games(plan, state, items, ops, today, config):
    days = unclosed_days(plan, state, items, today)
    if not days:
        return [NOTHING_TO_CLOSE]
    try:
        games = fetch_rapid_games(archive_months(days, config), config["user"])
    except (OSError, ValueError) as exc:
        return [f"games: skipped, Chess.com archive unavailable ({exc})"]
    filled = 0
    extras = []
    for day in days:
        start, end = game_window(day, config)
        played = [g for g in games if start <= g["end_time"] < end]
        titles = game_titles(plan, day)
        slots = sorted(
            (i for i in items if i["day"] == day and i["title"] in titles),
            key=lambda i: (titles[i["title"]], i["slot"], i["created"]),
        )
        for slot, game in zip(slots, played):
            if slot["completed"]:
                continue
            position = games.index(game)
            previous = games[position - 1] if position else None
            plan_update(ops, slot, notes=with_block(slot["notes"], game_block(game, previous, day, config)), completed=True)
            print(f"games {day_label(day)} {slot['title']} <- {game['url']}")
            filled += 1
        if len(played) > len(slots):
            note_tokens = {
                token
                for item in items
                if item["day"] == day and item["list"] == plan["lists"]["games"] and item["title"] not in titles
                for token in item["notes"].split()
            }
            missing = [g["url"] for g in played[len(slots):] if g["url"] not in note_tokens]
            if missing:
                extras.append(f"games: {day} has {len(missing)} rapid game(s) with no item: {' '.join(missing)}")
    state["closed_through"] = days[-1].isoformat()
    return [f"games: {days[0]}..{days[-1]} checked, {filled} item(s) filled"] + extras


def slot_title(plan, day, text):
    template = plan["templates"][TEMPLATE_BY_WEEKDAY.get(day.weekday(), "weekday")]
    if text == WEEKLY_TEXT:
        template = template + plan["templates"].get("sunday", [])
    return next((slot_names(slot) for slot in template + plan.get("paused_slots", []) if slot.get("body") == text), [])


def is_paused(item, config):
    return any(line.strip().startswith(config["paused"]) for line in item["notes"].split("\n"))


def local_day(stamp, zone):
    if not stamp:
        return None
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone).date()


def training_day(moment, config):
    return (moment.astimezone(config["timezone"]) - datetime.timedelta(hours=config["day_start"])).date()


def attempt_day(stamp, config):
    if not stamp:
        return None
    moment = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return training_day(moment if moment.tzinfo else moment.replace(tzinfo=config["timezone"]), config)


def early_completion_day(item, config):
    day = attempt_day(item.get("completed_at"), config)
    return day if day is not None and day < item["day"] else None


def load_attempts(mode):
    done = subprocess.run(ATTEMPTS_COMMAND + (mode,), capture_output=True, text=True, timeout=ATTEMPTS_TIMEOUT)
    if f"invalid choice: '{mode}'" in done.stderr:
        raise ValueError(NOT_ON_BOARD)
    if done.returncode != 0:
        raise ValueError((done.stderr.strip().splitlines() or [f"exit {done.returncode}"])[-1])
    answer = json.loads(done.stdout)
    if answer.get("mode") != mode:
        raise ValueError(f"the board answered for {answer.get('mode')!r}")
    return answer


def listed(labels, at_most):
    shown = " · ".join(labels[:at_most])
    return shown + (f" +{len(labels) - at_most} more" if len(labels) > at_most else "")


def move_label(san, uci, kind):
    match = SAN_MOVE.match(san.rstrip("+#"))
    piece = PIECE_NAMES.get(match.group(1), "Pawn") if match else "Pawn"
    return f"{piece} {uci[2:4]} {kind} ({san})"


def threat_label(doc_id, record):
    if not record or not record.get("pv_san") or not record.get("pv"):
        return doc_id
    return move_label(record["pv_san"][0], record["pv"][0], THREAT_KINDS.get(record.get("kind"), "threat"))


def safety_label(doc_id, record):
    if not record or not record.get("move_san"):
        return doc_id
    label = record.get("kind_label")
    return f"{record['move_san']} ({label})" if label else record["move_san"]


def scan_label(doc_id, record):
    if not record or not record.get("best_san"):
        return doc_id
    label = record.get("motif_label")
    return f"{record['best_san']} ({label})" if label else record["best_san"]


def canonical_groups(docs, records):
    aliases = {card_id: record["alias_of"] for card_id, record in records.items() if record.get("alias_of")}
    groups = {}
    for card_id in sorted(set(records) | set(docs)):
        canonical = aliases.get(card_id, card_id)
        members = groups.setdefault(canonical, [canonical])
        if card_id != canonical:
            members.append(card_id)
    return groups


def day_attempt(doc, day, config):
    return next((attempt for attempt in doc.get("history") or [] if attempt_day(attempt.get("at"), config) == day), None)


def day_answers(docs, records, day, config):
    answers = []
    for card_id, members in canonical_groups(docs, records).items():
        attempts = [day_attempt(docs[member], day, config) for member in members if docs.get(member)]
        attempts = [attempt for attempt in attempts if attempt]
        if attempts:
            answers.append((card_id, min(attempts, key=lambda attempt: attempt.get("at") or "")))
    return answers


def board_answers(answer, day, config):
    records = answer["records"]
    return [
        (card_id, attempt, attempt.get("expected") or records.get(card_id, {}).get("expected"))
        for card_id, attempt in day_answers(answer["docs"], records, day, config)
    ]


def day_queue(answer, day):
    return answer.get("queue", {}).get(day.isoformat())


def board_goal(queue):
    return QUIZ_GOAL if queue is None else min(QUIZ_GOAL, queue)


def puzzle_completion(answered, target, config):
    if not answered:
        return "untouched"
    minimum = config["partial_min_share"]
    if target is None:
        return "no_target" if minimum > 0 else "partial"
    if answered >= target:
        return "done"
    return "partial" if answered / target >= minimum else "below_threshold"


def board_score(answers, queue, order=()):
    answered = f"{len(answers)} answered" + (f" of {queue} served" if board_goal(queue) < QUIZ_GOAL else "")
    right = sum(1 for _, attempt, _ in answers if attempt.get("ok"))
    sides = []
    for side in order:
        attempts = [attempt for _, attempt, expected in answers if expected == side]
        if attempts:
            correct = sum(1 for attempt in attempts if attempt.get("ok"))
            sides.append(f"{QUIZ_SIDES[side]} {correct}/{len(attempts)}")
    line = f"{answered} · right first try {right}/{len(answers)}"
    if sides:
        line += " (" + " · ".join(sides) + ")"
    return line


def board_median(answers):
    secs = [attempt["secs"] for _, attempt, _ in answers if isinstance(attempt.get("secs"), (int, float))]
    return [f"median {round(statistics.median(secs))} s/card"] if secs else []


def board_line(answers, queue, hit, clear, caught_word, caught, alarms, missed):
    sides = {side: [attempt for _, attempt, expected in answers if expected == side] for side in (hit, clear)}
    right = lambda attempts: sum(1 for attempt in attempts if attempt.get("ok"))
    parts = [
        f"{board_score(answers, queue)} "
        f"({QUIZ_SIDES[hit]} {right(sides[hit])}/{len(sides[hit])}, {caught_word} {caught}/{len(sides[hit])} · "
        f"{QUIZ_SIDES[clear]} {right(sides[clear])}/{len(sides[clear])})",
        f"false alarms {alarms}",
    ]
    parts += board_median(answers)
    parts += [f"missed {QUIZ_SIDES[hit]}: " + listed(missed, MISSED_LISTED)] if missed else []
    return " · ".join(parts)


def threat_line(answers, queue, missed):
    line = board_score(answers, queue, ("threat", "none", "free"))
    if missed:
        line += " · missed threats: " + listed(missed, MISSED_LISTED)
    return line


def mate_tasks(tracker, fresh_mate, day):
    tasks = {task_key(a["course"], a["task_id"]): dict(a, id=a["task_id"]) for a in tracker["attempts"]
             if a["day"] == day.isoformat() and is_mate_defense(a)}
    for key, solve in fresh_mate.items():
        tasks[key] = dict(tasks.get(key, {}), **solve)
    return tasks


def mate_summary(tasks, themes, config):
    captions = {task_key(a["course"], a["lesson"]): a["theme"] for a in tasks.values() if a.get("theme")}
    captions.update(themes)
    counts = {}
    for task in tasks.values():
        key = task_key(task["course"], task["lesson"])
        counts[key] = counts.get(key, 0) + 1
    n = len(tasks)
    parts = [f"{n} solved"]
    for key in MATE_LESSON_KEYS:
        if key in counts:
            parts.append(f"{captions.get(key) or key} ×{counts[key]}")
    lines = [" · ".join(parts)] if n else []
    if tasks:
        lines += score_lines(tasks.values(), None, config)
    return puzzle_completion(n, QUIZ_GOAL, config), lines


def threat_summary(answer, day, config):
    answers = board_answers(answer, day, config)
    queue = day_queue(answer, day)
    if not answers:
        return "untouched", ["no cards served"] if queue == 0 else []
    missed = [
        threat_label(card_id, answer["records"].get(card_id))
        for card_id, attempt, expected in answers if expected == "threat" and not attempt.get("ok")
    ]
    return puzzle_completion(len(answers), board_goal(queue), config), [threat_line(answers, queue, missed)]


def safety_summary(answer, day, config):
    answers = board_answers(answer, day, config)
    queue = day_queue(answer, day)
    if not answers:
        return "untouched", ["no cards served"] if queue == 0 else []
    unsafe = [attempt for _, attempt, expected in answers if expected == "unsafe"]
    flagged = sum(1 for attempt in unsafe if attempt.get("answer") != "safe")
    alarms = sum(1 for _, attempt, expected in answers if expected == "safe" and attempt.get("answer") != "safe")
    missed = [safety_label(card_id, answer["records"].get(card_id)) for card_id, attempt, expected in answers if expected == "unsafe" and not attempt.get("ok")]
    return puzzle_completion(len(answers), board_goal(queue), config), [board_line(answers, queue, "unsafe", "safe", "flagged", flagged, alarms, missed)]


def scan_summary(answer, day, config):
    answers = board_answers(answer, day, config)
    queue = day_queue(answer, day)
    if not answers:
        return "untouched", ["no cards served"] if queue == 0 else []
    tactic = [attempt for _, attempt, expected in answers if expected == "tactic"]
    called = sum(1 for attempt in tactic if attempt.get("call") == "tactic")
    alarms = sum(1 for _, attempt, expected in answers if expected == "no_tactic" and attempt.get("call") == "tactic")
    missed = [scan_label(card_id, answer["records"].get(card_id)) for card_id, attempt, expected in answers if expected == "tactic" and attempt.get("call") == "no_tactic"]
    return puzzle_completion(len(answers), board_goal(queue), config), [board_line(answers, queue, "tactic", "no_tactic", "called", called, alarms, missed)]


def quiz_summary(answer, day, config, key, sides):
    answers = [
        (card_id, attempt, attempt.get(key))
        for card_id, attempt in day_answers(answer["docs"], answer["records"], day, config)
    ]
    queue = day_queue(answer, day)
    if not answers:
        return "untouched", ["no cards served"] if queue == 0 else []
    parts = [board_score(answers, queue, sides)] + board_median(answers)
    return puzzle_completion(len(answers), board_goal(queue), config), [" · ".join(parts)]


def endgame_summary(answer, day, config):
    return quiz_summary(answer, day, config, "goal", ("win", "draw"))


def lines_summary(answer, day, config):
    return quiz_summary(answer, day, config, "kind", ("hanging", "reply"))


def deck_label(doc_id, record):
    if not record:
        return doc_id
    if "played_san" not in record:
        return f"{record['best_san']} ({record.get('label', doc_id)})"
    secs = record.get("secs")
    spent = f" in {secs:g}s" if isinstance(secs, (int, float)) else ""
    return f"{record['best_san']} (played {record['played_san']}{spent})"


def deck_score(answers, records):
    games, ck = [], []
    for card_id, attempt in answers:
        if "played_san" in records.get(card_id, {}):
            games.append(bool(attempt.get("ok")))
        elif card_id.startswith(CK_BOARD_PREFIX) and card_id in records:
            ck.append(bool(attempt.get("ok")))
    right = sum(1 for _, attempt in answers if attempt.get("ok"))
    line = f"right first try {right}/{len(answers)}"
    if games and ck:
        line += f" (games {sum(games)}/{len(games)} · Chess King {sum(ck)}/{len(ck)})"
    return line


def deck_summary(answer, day, config):
    records = answer["records"]
    answers = day_answers(answer["docs"], records, day, config)
    queue = day_queue(answer, day)
    wanted = queue["due"] + queue["new"] if queue else None
    if not answers:
        return "untouched", ["no cards due"] if wanted == 0 else []
    secs = [attempt["secs"] for _, attempt in answers if isinstance(attempt.get("secs"), (int, float))]
    missed = [deck_label(card_id, records.get(card_id)) for card_id, attempt in answers if not attempt.get("ok")]
    parts = [
        f"{len(answers)} answered of {wanted} ({queue['due']} due + {queue['new']} new)" if queue else f"{len(answers)} answered (no queue for {day_label(day)})",
        deck_score(answers, records),
    ]
    parts += [f"median {round(statistics.median(secs))} s/card"] if secs else []
    parts += ["missed cards: " + listed(missed, MISSED_LISTED)] if missed else []
    return puzzle_completion(len(answers), wanted, config), [" · ".join(parts)]


def settle_puzzle(item, ops, day, verdict, lines, config, puzzle_progress=None):
    if has_result_block(item, config):
        return "already"
    if item["completed"] and verdict != "done":
        verdict = "ticked"
        header = f"{block_marker(config, 'result', day, ' auto-checked')} {BY_HAND_MARK}"
    elif verdict == "no_target":
        return verdict
    elif verdict in ("done", "partial"):
        header = block_marker(config, "result", day, f" {verdict} · auto-checked")
    else:
        if verdict == "below_threshold" and puzzle_progress is not None:
            puzzle_progress[item["id"]] = "\n".join([block_marker(config, "progress", day)] + lines)
        return "untouched"
    block = "\n".join([header] + (lines or [NOTHING_FOUND]))
    plan_update(ops, item, notes=with_block(item["notes"], block), completed=True)
    return verdict


BOARD_PARTS = {
    THREAT_TEXT: "Threats",
    SCAN_TEXT: "Tactic or not?",
    SAFETY_TEXT: "Safety",
    DECK_TEXT: "From your games",
    ENDGAME_TEXT: "Endgames",
    LINES_TEXT: "Line vision",
}
PUZZLE_SOURCES = {
    THREAT_TEXT: ("threats", threat_summary),
    SAFETY_TEXT: ("safety", safety_summary),
    DECK_TEXT: ("deck", deck_summary),
    SCAN_TEXT: ("scan", scan_summary),
    ENDGAME_TEXT: ("endgame", endgame_summary),
    LINES_TEXT: ("lines", lines_summary),
}


def check_puzzles(plan, state, items, ops, today, config, failed_modes=None, puzzle_progress=None, no_target_ids=None):
    days = unclosed_days(plan, state, items, today)
    if not days:
        return ["puzzles: no unclosed day to check"]
    report, verdicts = [], []
    if failed_modes is None:
        failed_modes = set()
    found = {}
    for text in (*PUZZLE_SOURCES, BOARD_TEXT):
        found[text] = {}
        for day in days:
            names = slot_title(plan, day, text)
            item = min((i for i in items if i["day"] == day and i["title"] in names and not is_paused(i, config)),
                       key=stream_order, default=None)
            if item:
                found[text][day] = item
    summaries, empty = {}, set()
    for text, (mode, summarise) in PUZZLE_SOURCES.items():
        wanted = set(found[text])
        if text in BOARD_PARTS:
            wanted.update(found[BOARD_TEXT])
        if not wanted:
            continue
        try:
            answer = load_attempts(mode)
            by_day = {}
            for day in sorted(wanted):
                verdict, lines = summarise(answer, day, config)
                by_day[day] = verdict, lines
                if verdict != "untouched" or day not in found[BOARD_TEXT] or text not in BOARD_PARTS:
                    continue
                queue = day_queue(answer, day)
                if text == DECK_TEXT and queue:
                    queue = queue["due"] + queue["new"]
                if queue == 0:
                    empty.add((text, day))
            summaries[text] = by_day
        except Exception as exc:
            failed_modes.add(mode)
            report.append(f"puzzles: {mode} unavailable ({exc})")
            if str(exc) == NOT_ON_BOARD:
                summaries[text] = {day: ("untouched", []) for day in found[text]}
    if not any(PUZZLE_SOURCES[text][0] in failed_modes for text in BOARD_PARTS):
        summaries[BOARD_TEXT] = {}
        for day in found[BOARD_TEXT]:
            parts, lines = set(), []
            for text, name in BOARD_PARTS.items():
                verdict, part_lines = summaries[text][day]
                if (text, day) not in empty:
                    parts.add(verdict)
                lines.append(f"{name}: {' · '.join(part_lines) or 'not started'}")
            if parts == {"done"}:
                verdict = "done"
            elif config["partial_min_share"] < 1 and parts and parts <= {"done", "partial"}:
                verdict = "partial"
            elif "no_target" in parts:
                verdict = "no_target"
            else:
                verdict = "below_threshold" if parts - {"untouched"} else "untouched"
            summaries[BOARD_TEXT][day] = verdict, lines
    for text, by_day in summaries.items():
        for day, item in found[text].items():
            verdict, lines = by_day[day]
            verdict = settle_puzzle(item, ops, day, verdict, lines, config, puzzle_progress)
            if verdict == "no_target" and no_target_ids is not None:
                no_target_ids.add(item["id"])
            print(f"puzzles {day_label(day)} {item['title']} -> {verdict}")
            verdicts.append(verdict)
    counts = ", ".join(
        f"{verdicts.count(v)} {v}" for v in ("done", "partial", "ticked", "untouched", "already", "no_target") if v in verdicts
    )
    return report + [f"puzzles: {days[0]}..{days[-1]} checked ({counts or 'no items'})"]


def is_chess_king(item, config):
    return item["title"].startswith(tuple(config["forms"]["chess_king"]))


def override_line(notes, config):
    lines = [line.strip() for line in notes.split("\n") if line.strip().startswith(config["overrides"])]
    return lines[-1] if lines else None


def defense_range(item, config):
    match = found(config["range"], item["title"])
    if not match or int(match.group(1)) not in DEFENSE_LEVEL_LESSONS:
        return None
    first = int(match.group(2))
    return int(match.group(1)), first, int(match.group(3) or first)


def count_pool(title, config):
    for prefixes, pool in config["pools"]:
        if title.startswith(prefixes):
            return pool
    return "any" if is_placeholder(title, config) else None


def in_pool(pool, solve, chapter=None, all_topics=False):
    if all_topics or solve["course"] == ALL_ATTACK_COURSE:
        return all_topics and pool == "attack" and solve["course"] == ALL_ATTACK_COURSE
    if pool == "attack":
        return solve["course"] == ATTACK_COURSE and (solve["chapter"] == chapter if chapter else solve["chapter"] in ATTACK_CHAPTERS)
    if pool == "defense":
        return solve["course"] == DEFENSE_COURSE
    return True


def plan_files(folder):
    names = sorted(name for name in os.listdir(folder) if name.endswith(".json")) if os.path.isdir(folder) else []
    plans = []
    for name in names:
        try:
            plan = load_json(os.path.join(folder, name), None)
        except (OSError, ValueError):
            continue
        if isinstance(plan, dict):
            plans.append(plan)
    return plans


def planned_chapters(folder):
    return {
        entry["marker"]: entry["chapter"]
        for plan in plan_files(folder)
        for entry in plan.get("rounds", []) + plan.get("topups", [])
        if entry.get("marker") and entry.get("chapter")
    }


def chapter_names(folder):
    return {int(chapter): entry for plan in plan_files(folder) for chapter, entry in plan.get("chapters", {}).items()}


def chapter_number(instruction, config):
    spans = {match.groups() for pattern in config["chapter"] for match in pattern.finditer(instruction)}
    if len(spans) != 1:
        return None
    first, last = spans.pop()
    return int(first) if last is None else None


def instruction_text(notes, config):
    patterns = config["why"] + config["topup_why"]
    while marker := found(patterns, notes):
        notes = notes[:marker.start()]
    for marker in config["blocks"] + config["progress_blocks"]:
        notes = notes.partition(marker)[0]
    return notes


def all_attack_round(band, config, size=DEFAULT_ROUND_SIZE):
    write = config["write"]
    title = f"{write['ck_attack']} ECT 2 {write['ck_tasks'].format(n=size)}"
    if not band:
        return title, ALL_ATTACK_INSTRUCTION
    span = f"{band[0]}~{band[1]}"
    instruction = (
        f"{ALL_ATTACK_INSTRUCTION} → New → {write['difficulty']} {span} → {size} tasks. "
        "Before moving, list every check, capture and threat. For a capture, count the attackers again. Mark the round complete when you finish."
    )
    return f"{title} (all topics {span})", instruction


def is_all_attack(item, config):
    if count_pool(item.get("title", ""), config) != "attack":
        return False
    return instruction_text(item.get("notes", ""), config).lstrip().startswith(ALL_ATTACK_INSTRUCTION)


def round_chapter(item, chapters, names, config):
    if is_all_attack(item, config):
        return None
    notes = item["notes"]
    if not override_line(notes, config):
        for marker, chapter in chapters.items():
            if marker in notes:
                return chapter
    number = chapter_number(instruction_text(notes, config), config)
    if number is None:
        return None
    ids = [chapter for chapter, entry in names.items() if chapter_number(entry.get("instruction", ""), config) == number]
    return ids[0] if len(ids) == 1 else None


def round_size(title, config):
    match = found(config["tasks"], title)
    return int(match.group("n")) if match else DEFAULT_ROUND_SIZE


def round_band(notes, config):
    match = found(config["difficulty"], instruction_text(notes, config))
    return (int(match.group(1)), int(match.group(2))) if match else None


def task_key(course, task_id):
    return f"{course}/{task_id}"


MATE_LESSON_KEYS = dict.fromkeys(
    task_key(course, lesson) for course, lessons in MATE_DEFENSE_LESSONS.items() for lesson in lessons
).keys()


def mate_read_error(result):
    if result.get("mateError") is not None:
        return result["mateError"]
    mate = result.get("mate")
    if not isinstance(mate, dict):
        return "no mate lessons in the readout"
    missing = MATE_LESSON_KEYS - mate.keys()
    return "missing " + ", ".join(sorted(missing)) if missing else None


def is_mate_defense(solve):
    return solve["lesson"] in MATE_DEFENSE_LESSONS.get(solve["course"], ())


def known_tasks(snapshot):
    return {
        task_key(lesson.split("/")[0], task_id)
        for lesson, tasks in snapshot["lessons"].items()
        for task_id in tasks
    }


def tasks_by_position(result):
    explained = {(solve["course"], solve["id"]): solve.get("explained") for solve in result.get("new", [])}
    lessons = {}
    for block in result["ranges"]:
        positions = lessons.setdefault((block["course"], block["lesson"]), {})
        for pos, task_id, solved, progress, line in block["tasks"]:
            positions[pos] = {
                "pos": pos,
                "id": task_id,
                "solved": solved,
                "progress": progress,
                "line": line,
                "explained": explained.get((block["course"], task_id)),
            }
    return lessons


def task_label(task):
    if task.get("pos"):
        return f"#{task['pos']} (id {task['id']}, {task['progress']:.2f})"
    return f"id {task['id']} ({task['progress']:.2f})"


def task_short_label(task):
    if task.get("pos"):
        return f"#{task['pos']} ({task['progress']:.2f})"
    return task_label(task)


def score_lines(tasks, comparison, config):
    clean = sum(1 for t in tasks if t["progress"] >= CLEAN_SCORE)
    average = sum(t["progress"] for t in tasks) / len(tasks)
    lines = [f"clean {clean}/{len(tasks)} · {config['write']['average_score']} {average:.2f} (max 1.0)"]
    if comparison:
        lines.append(comparison)
    for task in tasks:
        if task["progress"] < MISS_SCORE:
            answer = task.get("explained") or line_text(task.get("line"))
            lines.append(f"missed {task_label(task)}" + (f" answer: {answer}" if answer else ""))
    half = [t for t in tasks if MISS_SCORE <= t["progress"] < CLEAN_SCORE]
    if half:
        lines.append("half right " + " · ".join(task_short_label(t) for t in half))
    return lines


def finish_round(item, ops, tasks, comparison, solved_on, short_by_hand, config):
    if solved_on:
        header = block_marker(config, "result", solved_on, " solved ahead")
    else:
        header = block_marker(config, "result", item["day"], " auto-checked")
    if short_by_hand:
        header = f"{header} {BY_HAND_MARK}"
    block = "\n".join([header] + (score_lines(tasks, comparison, config) if tasks else [NOTHING_FOUND]))
    moved_to = solved_on
    if solved_on and item["completed"] and not tasks:
        moved_to = early_completion_day(item, config)
    plan_update(ops, item, notes=with_block(item["notes"], block), completed=True, day=moved_to)


def record_progress(item, ops, tasks, total, title, comparison, solved_on, config):
    marker = block_marker(config, "ahead", solved_on) if solved_on else block_marker(config, "progress", item["day"])
    block = "\n".join([f"{marker} {len(tasks)}/{total} solved"] + score_lines(tasks, comparison, config))
    plan_update(ops, item, title=title, notes=with_block(item["notes"], block))


def settle_range(item, span, positions, stats, fresh_keys, ops, solved_on, config, credits=None):
    level, first, last = span
    wanted = list(range(first, last + 1))
    if any(pos not in positions for pos in wanted):
        return "no data"
    tasks = [positions[pos] for pos in wanted]
    solved = [t for t in tasks if t["solved"]]
    fresh = fresh_keys.intersection(task_key(DEFENSE_COURSE, t["id"]) for t in solved)
    if credits is not None:
        for key in fresh:
            credits.setdefault(key, (item, None))
    comparison = f"same level so far: average {stats[1]:.2f}" if stats else None
    if item["completed"]:
        finish_round(item, ops, solved, comparison, solved_on, len(solved) < len(tasks), config)
        return "ticked"
    if not solved:
        return "untouched"
    if len(solved) == len(tasks):
        finish_round(item, ops, solved, comparison, solved_on, False, config)
        return "done"
    if not fresh:
        return "untouched"
    left = [t["pos"] for t in tasks if not t["solved"]]
    if left != list(range(left[0], left[-1] + 1)):
        label = f"{len(left)} left (#{first}~{last})"
    elif len(left) > 1:
        label = f"#{left[0]}~{left[-1]}"
    else:
        label = f"#{left[0]}"
    title = f"{config['write']['ck_range']} {level} {label}"
    record_progress(item, ops, solved, len(tasks), title, comparison, solved_on, config)
    return "partial"


def round_tasks(solves):
    return [{"id": s["id"], "progress": s["progress"], "line": s.get("line"), "explained": s.get("explained")} for s in solves]


def solve_band(solves):
    points = [solve.get("points") for solve in solves]
    if not points or not all(isinstance(value, (int, float)) for value in points):
        return None
    low = int(min(points)) // BAND_STEP * BAND_STEP
    return low, max(-(-int(max(points)) // BAND_STEP) * BAND_STEP, low + BAND_STEP)


def extra_rounds(available, names, items, closing_day, list_name, config, credits=None):
    rounds = []
    groups = {}
    for solve in available:
        if solve["course"] == ALL_ATTACK_COURSE:
            groups.setdefault(None, []).append(solve)
        elif in_pool("attack", solve) and names.get(solve["chapter"]):
            groups.setdefault(solve["chapter"], []).append(solve)
    for chapter in sorted(groups, key=lambda key: key or 0):
        solves = groups[chapter]
        band = solve_band(solves)
        extra = EXTRA_NOTE.format(day=day_label(closing_day))
        if chapter is None:
            title, instruction = all_attack_round(band, config, len(solves))
            lead = [instruction, extra if band else f"{extra} {NO_BAND}"]
        elif band:
            entry = names[chapter]
            title = entry["title"].format(n=len(solves), low=band[0], high=band[1])
            lead = [entry["instruction"].format(n=len(solves), low=band[0], high=band[1]), extra]
        else:
            title = names[chapter]["title"].replace(" {low}~{high}", "").format(n=len(solves))
            lead = [f"{extra} {NO_BAND}"]
        tasks = round_tasks(solves)
        lines = [block_marker(config, "result", closing_day, " done")] + score_lines(tasks, None, config)
        clean = [task_short_label(task) for task in tasks if task["progress"] >= CLEAN_SCORE]
        if clean:
            lines.append("clean tasks " + " · ".join(clean))
        row = (closing_day.isoformat(), title, "\n".join(lead + [""] + lines), list_name)
        stored_notes = re.sub(r"\\n|[\v\f\x85\u2028\u2029]", "\n", to_row(row).split("\t")[2])
        made = next((item for item in items
                     if item["day"] == closing_day and item["title"] == title and item["notes"] == stored_notes), None)
        if credits is not None:
            item = made or {"title": title, "notes": stored_notes}
            for solve in solves:
                credits[task_key(solve["course"], solve["id"])] = (item, band)
        rounds.append((None if made else row, solves))
    return rounds


def add_completed(plan, items, rows):
    known = {item["id"] for item in items}
    wanted = {(row[0], row[1]) for row in rows}
    add_items(plan, rows)
    lists = chess_lists(plan)
    made = [item for item in load_close_items(lists) if item["id"] not in known and (item["date"], item["title"]) in wanted]
    if len(made) != len(rows):
        raise RuntimeError(f"extra rounds: found {len(made)} of {len(rows)} new item(s)")
    run_reminders("update", *lists, stdin=json.dumps([{"id": item["id"], "completed": True} for item in made], ensure_ascii=False))
    return [dict(item, completed=True) for item in made]


def settle_count(item, taken, wanted, ops, solved_on, config):
    tasks = round_tasks(taken)
    if item["completed"]:
        finish_round(item, ops, tasks, None, solved_on, len(taken) < wanted, config)
        return "ticked"
    if not taken:
        return "untouched"
    if len(taken) >= wanted:
        finish_round(item, ops, tasks, None, solved_on, False, config)
        return "done"
    match = found(config["tasks"], item["title"])
    stem = item["title"][: match.start()] if match else f"{item['title']} "
    title = stem + config["write"]["ck_left"].format(n=wanted - len(taken))
    record_progress(item, ops, tasks, wanted, title, None, solved_on, config)
    return "partial"


def describe_verdict(item, title, day, verdict, solved_on, detail=""):
    if solved_on and verdict not in ("done", "partial", "ticked"):
        return
    renamed = f" as {item['title']}" if item["title"] != title else ""
    moved = f", moved to {day_label(item['day'])}" if item["day"] != day else ""
    tag = "ck-ahead" if solved_on else "ck"
    print(f"{tag} {day_label(day)} {title} -> {verdict}{detail}{renamed}{moved}")


def settle_items(group, pools, result, positions, fresh_keys, available, ops, solved_on, config, chapters, names, credits):
    ticked = [i for i in group if i["completed"]]
    planned = [i for i in group if not i["completed"]]
    verdicts = []
    for item in group:
        span = defense_range(item, config)
        if not span:
            continue
        lesson_id = DEFENSE_LEVEL_LESSONS[span[0]]
        stats = result.get("lessonStats", {}).get(f"{DEFENSE_COURSE}/{lesson_id}")
        title, day = item["title"], item["day"]
        lesson = positions.get((DEFENSE_COURSE, lesson_id), {})
        verdict = settle_range(item, span, lesson, stats, fresh_keys, ops, solved_on, config, credits)
        describe_verdict(item, title, day, verdict, solved_on)
        verdicts.append((day, verdict))
    for members, member_pools in ((ticked, COUNT_POOL_ORDER), (planned, pools)):
        for pool in member_pools:
            for item in members:
                if defense_range(item, config) or count_pool(item["title"], config) != pool:
                    continue
                chapter = round_chapter(item, chapters, names, config) if pool == "attack" else None
                all_topics = pool == "attack" and is_all_attack(item, config)
                wanted = round_size(item["title"], config)
                taken = [s for s in available if in_pool(pool, s, chapter, all_topics)][:wanted]
                band = round_band(item["notes"], config)
                for solve in taken:
                    available.remove(solve)
                    credits[task_key(solve["course"], solve["id"])] = (item, band)
                title, day = item["title"], item["day"]
                verdict = settle_count(item, taken, wanted, ops, solved_on, config)
                describe_verdict(item, title, day, verdict, solved_on, f" ({len(taken)}/{wanted})")
                verdicts.append((day, verdict))
    return verdicts


def has_result_block(item, config):
    return any(marker in item["notes"] for marker in config["blocks"])


def needs_result(item, lookback, config):
    return not item["completed"] or (item["day"] >= lookback and not has_result_block(item, config))


def tracked_ranges(items, today, config):
    lookback = today - datetime.timedelta(days=LOOKBACK_DAYS)
    return [
        i
        for i in items
        if is_chess_king(i, config) and i["day"] and defense_range(i, config) and (not i["completed"] or i["day"] >= lookback)
    ]


def check_chess_king(plan, result, snapshot, items, ops, today, config, *, extras, credits):
    known = known_tasks(snapshot)
    fresh = [s for s in result["new"] if task_key(s["course"], s["id"]) not in known]
    fresh_keys = {task_key(s["course"], s["id"]) for s in fresh}
    positions = tasks_by_position(result)
    reserved = set()
    for item in tracked_ranges(items, today, config):
        level, first, last_pos = defense_range(item, config)
        lesson = positions.get((DEFENSE_COURSE, DEFENSE_LEVEL_LESSONS[level]), {})
        reserved |= {task_key(DEFENSE_COURSE, lesson[p]["id"]) for p in range(first, last_pos + 1) if p in lesson}
    lookback = today - datetime.timedelta(days=LOOKBACK_DAYS)
    last = today + datetime.timedelta(days=plan["horizon_days"])
    rounds = [i for i in items if is_chess_king(i, config) and i["day"]]
    past = sorted((i for i in rounds if i["day"] < today and needs_result(i, lookback, config)), key=stream_order)
    upcoming = sorted((i for i in rounds if today <= i["day"] <= last), key=stream_order)
    available = [s for s in fresh if not is_mate_defense(s) and task_key(s["course"], s["id"]) not in reserved]
    kept_for_ranges = len(fresh_keys & reserved)
    chapters = planned_chapters(PLANS_DIR)
    names = chapter_names(PLANS_DIR)
    verdicts = [v for _, v in settle_items(past, COUNT_POOL_ORDER, result, positions, fresh_keys, available, ops, None, config, chapters, names, credits)]
    closing_day = today - datetime.timedelta(days=1)
    scheduled = [(item, item["day"]) for item in upcoming]
    unchecked = []
    for item, day in scheduled:
        if needs_result(item, lookback, config):
            unchecked.append(item)
            continue
        done = early_completion_day(item, config)
        if done is not None:
            plan_update(ops, item, day=done)
            describe_verdict(item, item["title"], day, "ticked", closing_day)
    early = settle_items(unchecked, UPCOMING_POOL_ORDER, result, positions, fresh_keys, available, ops, closing_day, config, chapters, names, credits)
    planned = []
    if extras is not None:
        planned = extra_rounds(available, names, items, closing_day, plan["lists"]["chess_king"], config, credits)
        extras.extend(row for row, _ in planned if row)
        used = [solve for _, solves in planned for solve in solves]
        available = [solve for solve in available if solve not in used]
    for solve in fresh:
        snapshot["lessons"].setdefault(f"{solve['course']}/{solve['lesson']}", {})[str(solve["id"])] = solve["progress"]
    snapshot["at"] = result["at"]
    snapshot["pool"] = pool_record(result, config["timezone"], snapshot.get("pool"))
    counts = ", ".join(
        f"{verdicts.count(v)} {v}" for v in ("done", "partial", "ticked", "untouched", "no data") if v in verdicts
    )
    lines = [
        f"ck: {len(past)} past item(s) checked ({counts or 'none'}); "
        f"{len(fresh)} new solve(s), {kept_for_ranges} in range positions",
        pool_line(snapshot["pool"], result),
    ]
    if result.get("attackPool") is not None:
        lines.extend(attack_pool_lines(snapshot["pool"]["attack"], names))
    if planned:
        made = [row for row, _ in planned if row]
        lines.append(
            f"ck: {len(made)} extra round(s) for {sum(len(solves) for row, solves in planned if row)} solve(s) beyond the plan"
            + (f", {len(planned) - len(made)} already there" if len(made) < len(planned) else "")
        )
    if available:
        lines.append(f"ck: {len(available)} new solve(s) had no item")
    ahead = {
        "openings": [day for item, day in scheduled if item["day"] != day],
        "partial": sum(1 for _, verdict in early if verdict == "partial"),
    }
    return lines, ahead


def pool_record(result, zone, previous=None):
    stamp = {"at": result["at"], "day": local_day(result["at"], zone).isoformat()}
    record = {}
    pool = result.get("pool")
    if isinstance(pool, dict) and isinstance(pool.get("new"), dict):
        record = dict(stamp, new=pool["new"], lessons=pool.get("lessons"))
        if "chapters" in pool:
            record["chapters"] = pool["chapters"]
    attack = result.get("attackPool")
    if attack is not None:
        chapters = {}
        for lesson in attack["lessons"].values():
            chapter = chapters.setdefault(str(lesson["chapter"]), {"new": {}, "lessons": 0, "unscanned": 0})
            chapter["lessons"] += 1
            if lesson["new"] is None:
                chapter["unscanned"] += 1
            else:
                for band, count in lesson["new"].items():
                    chapter["new"][band] = chapter["new"].get(band, 0) + count
        record["attack"] = dict(stamp, lessons=attack["lessons"], chapters=chapters, error=result.get("attackPoolError"))
    elif previous and "attack" in previous:
        record["attack"] = previous["attack"]
    return record or None


def pool_bands(counts):
    bands = sorted(counts.items(), key=lambda pair: int(pair[0]))
    return " · ".join(f"{int(band)}~{int(band) + BAND_STEP} {count}" for band, count in bands) or "none"


def pool_line(pool, result):
    if not pool or "new" not in pool:
        return f"ck-pool: no New-task counts in the readout ({result.get('poolError') or 'the snippet predates them'})"
    return f"ck-pool: New tasks by difficulty in {pool['lessons']} lesson(s): {pool_bands(pool['new'])}"


def attack_pool_lines(attack, names):
    if attack["error"]:
        return [f"ck-pool: no attack counts in the readout ({attack['error']})"]
    lines = []
    for chapter, counts in sorted(attack["chapters"].items(), key=lambda pair: int(pair[0])):
        short = names.get(int(chapter), {}).get("short") or chapter
        pending = f", {counts['unscanned']} not counted yet" if counts["unscanned"] else ""
        lines.append(f"ck-pool: attack {short}: {pool_bands(counts['new'])} ({counts['lessons']} lesson(s){pending})")
    return lines


def load_ck_result(path, today, zone):
    name = os.path.basename(path)
    if not os.path.exists(path):
        return None, f"{name} missing"
    try:
        result = load_snippet_result(path)
    except ValueError as exc:
        return None, f"{name} unreadable ({exc})"
    if not isinstance(result, dict):
        return None, f"{name} is not a JSON object"
    if not result.get("ok"):
        return None, f"snippet failed: {result.get('error', 'no ok flag')}"
    taken = local_day(result["at"], zone)
    if taken != today:
        return None, f"result taken on {taken}, not {today}"
    return result, None


def lesson_ids(lessons):
    return {lesson: sorted(int(task_id) for task_id in tasks) for lesson, tasks in lessons.items()}


def miss_record(course, lesson, task_id, task, theme, day, progress):
    return {
        "id": f"ck-{course}-{task_id}",
        "course": course,
        "lesson": lesson,
        "task_id": task_id,
        "theme": theme,
        "day": day,
        "progress": progress,
        "fen": task.get("fen"),
        "line": task.get("line") or [],
        "refutations": [{"ply": ply, "eval": value, "moves": moves} for ply, value, moves in task.get("refutations") or []],
    }


def track_ck(result, tracker, misses, snapshot, day, *, credits, config, baseline=False):
    seen = known_tasks({"lessons": tracker["seen"]})
    logged = {(entry["course"], entry["task_id"], entry["day"]) for entry in tracker["attempts"]}
    saved = {miss["id"] for miss in misses}
    themes = result.get("themes") or {}
    attempts = 0
    missed = 0
    for solve in result["new"]:
        course, task_id = solve["course"], solve["id"]
        key = task_key(course, task_id)
        if key in seen and not (baseline and course == ALL_ATTACK_COURSE):
            continue
        theme = themes.get(f"{course}/{solve['lesson']}")
        if (course, task_id, day.isoformat()) not in logged and not (baseline and course == ALL_ATTACK_COURSE):
            item, band = credits.get(key, ({}, None))
            attempt = {
                "day": day.isoformat(),
                "course": course,
                "lesson": solve["lesson"],
                "theme": theme,
                "task_id": task_id,
                "progress": solve["progress"],
                "band": list(band) if band is not None else None,
                "at": result["at"],
                "points": int(solve["points"]) if solve.get("points") is not None else None,
                "item_id": item.get("id"),
            }
            if course == ALL_ATTACK_COURSE and item and is_all_attack(item, config):
                attempt["family"] = "attack_all"
            tracker["attempts"].append(attempt)
            attempts += 1
        if solve.get("task") and f"ck-{course}-{task_id}" not in saved:
            misses.append(miss_record(course, solve["lesson"], task_id, solve["task"], theme, day.isoformat(), solve["progress"]))
            print(f"ck-miss {day_label(day)} ck-{course}-{task_id} ({solve['progress']:.2f})")
            missed += 1
    tracker["seen"] = lesson_ids(snapshot["lessons"])
    return [f"ck-log: {attempts} attempt(s) logged, {missed} miss(es) saved"]


def merge_misses(result, snapshot, attempts, misses):
    saved = {miss["id"] for miss in misses}
    days = {(entry["course"], entry["task_id"]): entry["day"] for entry in attempts}
    themes = result.get("themes") or {}
    added = 0
    for miss in result["misses"]:
        course, lesson, task_id = miss["course"], miss["lesson"], miss["id"]
        if f"ck-{course}-{task_id}" in saved:
            continue
        key = f"{course}/{lesson}"
        progress = snapshot["lessons"].get(key, {}).get(str(task_id))
        misses.append(miss_record(course, lesson, task_id, miss["task"], themes.get(key), days.get((course, task_id)), progress))
        saved.add(f"ck-{course}-{task_id}")
        added += 1
    return added


def external_card(miss):
    return {
        "id": miss["id"],
        "solve_fen": miss["fen"],
        "moves": miss["line"],
        "label": f"Chess King · {miss['theme']}" if miss.get("theme") else "Chess King",
    }


def miss_order(miss):
    day = datetime.date.fromisoformat(miss["day"]).toordinal() if miss.get("day") else 0
    progress = miss.get("progress")
    return -day, progress if progress is not None else float("inf"), miss["id"]


def ck_board_check(cards):
    try:
        record_ids = load_attempts("deck")["records"].keys()
        board_ids = {card_id for card_id in record_ids if card_id.startswith(CK_BOARD_PREFIX)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as exc:
        return f"board check unavailable ({exc})"
    expected = (f"external:{card['id']}" for card in cards)
    missing = [card_id for card_id in expected if card_id not in board_ids]
    if missing:
        return f"{len(missing)} missing on the board: {listed(missing, MISSED_LISTED)}"
    return f"{len(board_ids)} on the board"


def write_ck_deck(misses=None, dry_run=False):
    if misses is None:
        misses = load_json(CK_MISSES_PATH, None)
    if misses is None:
        return "ck-deck: skipped (ck_misses.json missing)"
    if not os.path.isdir(os.path.dirname(EXTERNAL_CARDS_PATH)):
        return "ck-deck: skipped (board puzzles folder missing)"

    ready = [miss for miss in misses if miss.get("fen") and miss.get("line")]
    cards = [external_card(miss) for miss in sorted(ready, key=miss_order)]
    skipped = len(misses) - len(cards)
    skip_count = f", {skipped} skipped" if skipped else ""
    content = "".join(json.dumps(card, ensure_ascii=False, sort_keys=True) + "\n" for card in cards).encode("utf-8")
    try:
        with open(EXTERNAL_CARDS_PATH, "rb") as f:
            previous = f.read()
    except FileNotFoundError:
        previous = None

    if dry_run or content != previous:
        old_ids = {json.loads(line)["id"] for line in (previous or b"").splitlines() if line.strip()}
        new = sum(1 for card in cards if card["id"] not in old_ids)
        if dry_run:
            return f"ck-deck: would write {len(cards)} cards ({new} new){skip_count}"
        tmp = EXTERNAL_CARDS_PATH + ".tmp"
        with open(tmp, "wb") as f:
            f.write(content)
        os.replace(tmp, EXTERNAL_CARDS_PATH)
        status = f"{len(cards)} written ({new} new)"
    else:
        status = f"{len(cards)} unchanged"
    return f"ck-deck: {status}{skip_count}, {ck_board_check(cards)}"


def ck_deck_report(misses=None, dry_run=False):
    try:
        return write_ck_deck(misses, dry_run=dry_run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return f"ck-deck: failed ({exc})"


def ck_weekly(attempts):
    weeks = {}
    for entry in attempts:
        year, week, _ = datetime.date.fromisoformat(entry["day"]).isocalendar()
        theme = entry.get("theme") or f"{entry['course']}/{entry['lesson']}"
        weeks.setdefault(f"{year}-W{week:02d}", {}).setdefault(theme, []).append(entry["progress"])
    return {
        week: {
            theme: {
                "solved": len(scores),
                "perfect": sum(1 for score in scores if score >= CLEAN_SCORE),
                "mean_progress": round(sum(scores) / len(scores), 2),
            }
            for theme, scores in sorted(themes.items())
        }
        for week, themes in sorted(weeks.items())
    }


def stream_of(item, config):
    title, day = item["title"], item["day"]
    if day is None:
        return None
    if is_chess_king(item, config):
        return CK_CARRY
    if title.startswith(tuple(config["forms"]["lesson"])):
        return "sat_lesson" if TEMPLATE_BY_WEEKDAY.get(day.weekday()) == "saturday" else "weekday_lesson"
    for prefixes, stream in config["streams"]:
        if title.startswith(prefixes):
            return stream
    return None


def course_chapter(title):
    match = CHAPTER.match(title)
    return (match.group(1), int(match.group(2))) if match else None


def in_chapter_order(items):
    ordered = list(items)
    by_course = {}
    for index, item in enumerate(ordered):
        chapter = course_chapter(item["title"])
        if chapter:
            course, number = chapter
            by_course.setdefault(course, []).append((number, index))
    for entries in by_course.values():
        sorted_items = [ordered[index] for _, index in sorted(entries)]
        for (_, index), item in zip(entries, sorted_items):
            ordered[index] = item
    return ordered


def holder_order(item):
    return item["day"], item.get("new", False), item["slot"], item["created"], natural_key(item["title"])


def stream_holders(stream, members, openings, today, last, config):
    opened = [{"day": day, "list": list_name, "new": True, "slot": NO_SLOT, "created": "", "title": "", "notes": ""}
              for day, list_name in openings]
    open_ahead = [i for i in members if not i["completed"] and today <= i["day"] <= last]
    fixed = [i for i in open_ahead if stream == CK_CARRY and override_line(i["notes"], config)]
    slots = [i for i in open_ahead if all(i is not other for other in fixed)]
    holders = sorted(slots + opened, key=holder_order)
    return holders, fixed


def chapter_moves(streams, openings_by_stream, carry, today, last, config):
    courses = {}
    past_entries = []
    anchors = []
    for stream, members in sorted(streams.items()):
        members = sorted(members, key=stream_order)
        past = in_chapter_order([i for i in members if not i["completed"] and i["day"] < today])
        if past:
            holders, _ = stream_holders(stream, members, openings_by_stream.get(stream, ()), today, last, config)
            for index, item in enumerate(past):
                chapter = course_chapter(item["title"])
                if chapter:
                    course, number = chapter
                    landing = holders[index]["day"] if index < len(holders) else None
                    entry = {"number": number, "stream": stream, "item": item, "landing": landing}
                    courses.setdefault(course, []).append(entry)
                    past_entries.append(entry)
        for item in members:
            if not item["completed"] and item["day"] >= today:
                anchors.append((item["title"], stream, item["day"]))
    for stream, entries in sorted(carry.items()):
        for entry in entries:
            for part in entry.get("items", [entry]):
                anchors.append((part.get("name") or "", stream, None))
    for title, stream, day in anchors:
        chapter = course_chapter(title)
        if chapter:
            course, number = chapter
            courses.setdefault(course, []).append({"number": number, "stream": stream, "day": day})

    for entries in courses.values():
        past = sorted((e for e in entries if "item" in e), key=lambda e: e["number"], reverse=True)
        for entry in past:
            later = [e for e in entries if e["number"] > entry["number"]]
            if not later:
                continue
            nearest = min(later, key=lambda e: (e["number"], "item" not in e))
            if "item" in nearest:
                if "target" not in nearest and entry["landing"] is not None and (
                        nearest["landing"] is None or entry["landing"] <= nearest["landing"]):
                    continue
                target = nearest.get("target", nearest["stream"])
                reason = f"before ch.{nearest['number']}"
            else:
                anchor = min((e for e in later if "day" in e),
                             key=lambda e: (e["day"] is None, e["day"], e["number"]))
                day, landing = anchor["day"], entry["landing"]
                if landing is not None and (day is None or landing <= day):
                    continue
                target = anchor["stream"]
                where = "in carry" if day is None else f"on {day_label(day)}"
                reason = f"before ch.{anchor['number']} {where}"
            if target != entry["stream"]:
                entry["target"] = target
                entry["line"] = f"shift: {entry['stream']} -> {target} for {entry['item']['title']}, {reason}"
    return [(e["stream"], e["target"], e["item"], e["line"]) for e in past_entries if "target" in e]


def move_done_ahead(plan, items, ops, today, config, changed):
    last = today + datetime.timedelta(days=plan["horizon_days"])
    openings = {}
    for item in items:
        day = item["day"]
        if not item["completed"] or item["id"] in changed or day is None or not today <= day <= last:
            continue
        stream = stream_of(item, config)
        if stream in (None, CK_CARRY) or stream not in config["done_ahead_streams"]:
            continue
        done = early_completion_day(item, config)
        if done is None:
            continue
        plan_update(ops, item, day=done, notes=with_block(item["notes"], block_marker(config, "done_ahead", done)))
        print(f"done-ahead {stream} {day_label(day)} {item['title']} -> {day_label(done)}")
        openings.setdefault(stream, []).append((day, item["list"]))
    return openings


def ck_slot_names(plan, day, config):
    template = plan["templates"][TEMPLATE_BY_WEEKDAY.get(day.weekday(), "weekday")]
    return [slot["name"] for slot in template if is_placeholder(slot.get("name", ""), config)]


def ck_filler(plan, state, config):
    carried = take_carry(state, CK_CARRY)
    if carried:
        return carried["name"], carried["body"]
    slot = next(s for key in ("weekday", "saturday", "sunday") for s in plan["templates"][key]
                if is_placeholder(s.get("name", ""), config))
    return slot["name"], expand(slot["body"], plan["texts"])


def queue_filler(plan, state, stream):
    entry = next_from_queue(plan, state, stream)
    parts = entry.get("items", [entry])
    if len(parts) > 1:
        state.setdefault("carry", {}).setdefault(stream, []).insert(0, {"items": parts[1:]})
    return parts[0]["name"], expand(parts[0]["body"], plan["texts"])


def placeholder_title(plan, holders, index, config, fixed=()):
    holder = holders[index]
    if not holder.get("new") and is_placeholder(holder["title"], config):
        return holder["title"]
    names = ck_slot_names(plan, holder["day"], config)
    rank = sum(1 for other in holders[:index] if other["day"] == holder["day"])
    rank += sum(1 for other in fixed if other["day"] == holder["day"] and holder_order(other) < holder_order(holder))
    return names[min(rank, len(names) - 1)]


def course_order_lines(items, additions, carry, written, changed):
    layout = [(i["title"], i["day"]) for i in items
              if not i["completed"] and i["day"] is not None and i["id"] not in changed]
    layout.extend((row[1], datetime.date.fromisoformat(row[0])) for row in additions)
    scheduled = {}
    for title, day in layout:
        chapter = course_chapter(title)
        if chapter:
            course, number = chapter
            scheduled.setdefault(course, []).append((day, number))

    carried = {}
    positions = {}
    for stream, entries in carry.items():
        for index, entry in enumerate(entries):
            for part in entry.get("items", [entry]):
                chapter = course_chapter(part.get("name") or "")
                if chapter:
                    course, number = chapter
                    carried.setdefault(course, []).append((stream, index, number))
                    positions[stream, id(entry)] = index

    lines = []
    for title, day, stream, entry in written:
        in_carry = day is None
        chapter = course_chapter(title)
        if not chapter:
            continue
        course, number = chapter
        prefix = f"shift: course order: {course} ch.{number}"
        conflict = min(((position, m) for position, m in scheduled.get(course, ())
                        if m > number and (in_carry or position < day)), default=None)
        if conflict:
            position, m = conflict
            where = "in carry" if in_carry else f"on {day_label(day)}"
            lines.append(f"{prefix} {where} after ch.{m} on {day_label(position)}")
            continue
        if in_carry:
            index = positions[stream, id(entry)]
            later = [(s, j, m) for s, j, m in carried[course] if m > number]
            preceding = min(((j, m) for s, j, m in later if s == stream and j < index), default=None)
            if preceding:
                lines.append(f"{prefix} in carry after ch.{preceding[1]} in carry")
            else:
                elsewhere = min(((m, s) for s, _, m in later if s != stream), default=None)
                if elsewhere:
                    m, other_stream = elsewhere
                    lines.append(f"{prefix} in {stream} carry, ch.{m} in {other_stream} carry")
    return lines


def shift_streams(plan, state, items, ops, additions, today, ahead, config, changed=(), skipped=None, openings_by_stream=None):
    last = today + datetime.timedelta(days=plan["horizon_days"])
    openings_by_stream = dict(openings_by_stream or {})
    if ahead is not None:
        openings_by_stream[CK_CARRY] = [(day, plan["lists"]["chess_king"]) for day in ahead["openings"]]
    streams = {stream: [] for stream in openings_by_stream if stream != CK_CARRY}
    for item in items:
        stream = stream_of(item, config)
        if stream == CK_CARRY and ahead and ahead.get("skip_all_attack") and is_all_attack(item, config):
            continue
        if stream and (ahead is not None or stream != CK_CARRY):
            if item["id"] in changed:
                if skipped is not None and not item["completed"] and item["day"] < today:
                    skipped.add(item["id"])
                continue
            streams.setdefault(stream, []).append(item)
    carry = state.setdefault("carry", {})
    lines = []
    for source, target, item, line in chapter_moves(streams, openings_by_stream, carry, today, last, config):
        streams[source] = [member for member in streams[source] if member is not item]
        streams.setdefault(target, []).append(item)
        lines.append(line)

    written = []
    pulled = {}
    for stream, members in sorted(streams.items()):
        members.sort(key=stream_order)
        past = in_chapter_order([i for i in members if not i["completed"] and i["day"] < today])
        openings = openings_by_stream.get(stream, ())
        if not past and not openings:
            continue
        pulled[stream] = 0
        holders, fixed = stream_holders(stream, members, openings, today, last, config)
        rank = {id(holder): index for index, holder in enumerate(holders)}
        carried = config["write"]["carried"]
        contents = [(i["title"], with_line(i["notes"], carried.format(day=day_label(i["day"]))), None) for i in past]
        contents += [(h["title"], h["notes"], h) for h in holders if not h.get("new")]
        while len(contents) < len(holders):
            filler = ck_filler(plan, state, config) if stream == CK_CARRY else queue_filler(plan, state, stream)
            contents.append(filler + (None,))
        for index, (holder, (title, notes, source)) in enumerate(zip(holders, contents)):
            if is_placeholder(title, config):
                title = placeholder_title(plan, holders, index, config, fixed)
            if not holder.get("new") and (title, notes) == (holder["title"], holder["notes"]):
                continue
            if source is not None and rank[id(source)] > index:
                pulled[stream] += 1
            if holder.get("new"):
                print(f"shift {stream} {day_label(holder['day'])} new item <- {title}")
                additions.append((holder["day"].isoformat(), title, notes, holder["list"]))
            else:
                print(f"shift {stream} {day_label(holder['day'])} {holder['title']} <- {title}")
                plan_update(ops, holder, title=title, notes=notes)
            written.append((title, holder["day"], stream, None))
        tail = [{"name": title, "body": notes} for title, notes, _ in contents[len(holders):]]
        for entry in tail:
            print(f"shift {stream} carry <- {entry['name']}")
            written.append((entry["name"], None, stream, entry))
        carry[stream] = tail + carry.get(stream, [])
        for item in past:
            print(f"shift {stream} delete {day_label(item['day'])} {item['title']}")
            plan_delete(ops, items, item)
        lines.append(f"shift: {stream} moved {len(past)} past item(s) across {len(holders)} slot(s), {len(tail)} to carry")
        if openings and stream != CK_CARRY:
            lines.append(f"done-ahead: {stream} {len(openings)} re-dated, {pulled[stream]} pulled forward")

    lines.extend(course_order_lines(items, additions, carry, written, changed))
    if ahead and (ahead["openings"] or ahead["partial"]):
        lines.append(
            f"ck-ahead: {len(ahead['openings'])} done early, {ahead['partial']} partial, pulled {pulled.get(CK_CARRY, 0)} round(s) forward"
        )
    return lines or ["shift: nothing to move"]


def settle_undone(plan, days, items, ops, config, failed_modes, changed, skipped, no_target_ids):
    deleted, unknown, failed = {}, 0, 0
    no_queue = 0
    for day in days:
        tomorrow = day + datetime.timedelta(days=1)
        weekly = slot_title(plan, day, WEEKLY_TEXT)
        template = plan["templates"][TEMPLATE_BY_WEEKDAY.get(day.weekday(), "weekday")]
        daily = set(game_titles(plan, day))
        for slot in template:
            if "name" in slot and (slot.get("category") == "games" or slot.get("body") == "@retry"):
                daily.update(slot_names(slot))
        mate_titles = slot_title(plan, day, MATE_DEFENSE_TEXT)
        daily.update(mate_titles)
        unavailable = set(mate_titles) if MATE_DEFENSE_TEXT in failed_modes else set()
        board_titles = slot_title(plan, day, BOARD_TEXT)
        daily.update(board_titles)
        for text, (mode, _) in PUZZLE_SOURCES.items():
            names = slot_title(plan, day, text)
            daily.update(names)
            if mode in failed_modes:
                unavailable.update(names)
                if text in BOARD_PARTS:
                    unavailable.update(board_titles)
        for item in list(items):
            if item["day"] != day or item["completed"] or stream_of(item, config) is not None:
                continue
            if item["title"] in unavailable:
                failed += 1
                continue
            paused = is_paused(item, config)
            if not paused and item["title"] not in daily and item["title"] not in weekly:
                unknown += 1
                continue
            if item["id"] in changed:
                skipped.add(item["id"])
                continue
            if item["id"] in no_target_ids:
                no_queue += 1
                continue
            if item["title"] in weekly and not paused:
                duplicates = [i for i in items if i["day"] == tomorrow and i["title"] in weekly and not i["completed"]]
                skipped.update(i["id"] for i in duplicates if i["id"] in changed)
                conflicts = {key for key, current in changed.items() if current and current["day"] == tomorrow
                             and current["title"] in weekly and not current["completed"]}
                if conflicts:
                    skipped.update(conflicts)
                    continue
                for duplicate in duplicates:
                    if duplicate["id"] not in changed:
                        deleted[duplicate["id"]] = day.isoformat()
                        plan_delete(ops, items, duplicate)
                line = config["write"]["carried"].format(day=day_label(day))
                plan_update(ops, item, day=tomorrow, notes=with_line(item["notes"], line))
                continue
            deleted[item["id"]] = day.isoformat()
            plan_delete(ops, items, item)
    report = []
    if unknown:
        report.append(f"left open: {unknown} unknown item(s)")
    if failed:
        report.append(f"left open: {failed} (readout failed)")
    if no_queue:
        report.append(f"left open: {no_queue} (no queue size)")
    return deleted, report


def principle_blocks(notes, marker):
    return [block.strip() for block in BLOCK_BREAK.split(notes) if block.startswith(marker)]


def study_entry(item, day, config):
    url = URL.search(item["notes"])
    return {
        "item_id": item["id"],
        "day": day.isoformat(),
        "kind": stream_of(item, config),
        "title": item["title"],
        "url": url.group(0) if url else None,
        "principles": principle_blocks(item["notes"], tuple(f"[{form} ·" for form in config["forms"]["principles"])),
    }


def log_study(config, items, entries, latest, days=None, kinds=None):
    lookback = latest - datetime.timedelta(days=LOOKBACK_DAYS)
    logged = {entry["item_id"]: entry for entry in entries}
    added = 0
    updated = 0
    for item in sorted((i for i in items if i["completed"] and stream_of(i, config)), key=stream_order):
        known = logged.get(item["id"])
        if (known is None and item["day"] < lookback) or (days and item["day"] not in days):
            continue
        if kinds and stream_of(item, config) not in kinds:
            continue
        entry = study_entry(item, datetime.date.fromisoformat(known["day"]) if known else min(item["day"], latest), config)
        if known is None:
            entries.append(entry)
            logged[item["id"]] = entry
            print(f"study + {entry['day']} {entry['kind']} {entry['title']}")
            added += 1
        elif entry != known:
            known.update(entry)
            print(f"study ~ {entry['day']} {entry['kind']} {entry['title']}")
            updated += 1
    return [f"study: {added} new, {updated} updated" if added or updated else "study: nothing new"]


def fill_horizon(plan, state, items, today, dry_run, config, additions=()):
    targets = horizon(plan, today)
    present = {i["date"] for i in items if i["date"]}
    present.update(row[0] for row in additions)
    missing = missing_days(targets, present)
    if not missing:
        return f"fill: {targets[0]}..{targets[-1]} already present, nothing added"
    rows = [row for day in missing for row in build_day(plan, state, day, config)]
    days = ", ".join(d.isoformat() for d in missing)
    if dry_run:
        for row in rows:
            print("add " + " | ".join(row[:4]))
        return f"fill: would add {len(rows)} items for {days}"
    return f"fill: added {add_items(plan, rows)} items for {days}"


def run_entries(path, offset):
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        f.seek(offset)
        text = f.read().decode("utf-8", errors="replace")
    entries = []
    for line in text.splitlines():
        match = LOG_LINE.match(line)
        if match:
            entries.append((datetime.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S"), match.group(2)))
        elif line.strip():
            entries.append((None, line))
    return entries


def health_problems(entries, today, config):
    problems = []
    started = next((stamp for stamp, _ in entries if stamp), None)
    closed = all(message != NOTHING_TO_CLOSE for _, message in entries)
    start = config["day_start"]
    if started and closed and (started.date() != today or not start <= started.hour < start + LATE_HOURS):
        problems.append(
            {
                "step": "Late run",
                "fix": f"Ran {day_label(started.date())} {started:%H:%M}; keep the Mac awake at {start:02d}:00",
                "line": None,
            }
        )
    for _, message in entries:
        for pattern, step, fix in HEALTH_RULES:
            match = pattern.match(message)
            if match:
                problems.append({"step": step, "fix": fix.format(match.group(0), *match.groups()), "line": message})
                break
    return problems


def health_lines(problems):
    return list(dict.fromkeys(f"· {problem['step']}: {problem['fix']}" for problem in problems))


def health_block(problems, notes, today, clock, config):
    fresh = [line for line in health_lines(problems) if line not in notes]
    if fresh:
        return "\n".join([block_marker(config, "problem", today, clock)] + fresh)


def warning_item(items, today, config):
    warnings = tuple(config["forms"]["warning"])
    return next((i for i in items if i["day"] == today and i["title"].startswith(warnings)), None)


def weekly_item(items, today, plan):
    titles = slot_title(plan, today, WEEKLY_TEXT)
    return min((i for i in items if not i["completed"] and i["title"] in titles and i["day"] and i["day"] >= today),
               key=stream_order, default=None)


def health_change(problems, items, today, clock, config):
    if not problems:
        return None
    warning = warning_item(items, today, config)
    block = health_block(problems, warning["notes"] if warning else "", today, clock, config)
    if not block:
        return "already", None
    steps = list(dict.fromkeys(problem["step"] for problem in problems))
    if warning is None:
        return "add", (today.isoformat(), f"{config['write']['warning']}: {' · '.join(steps)}", block)
    named = warning["title"].split(": ", 1)[1].split(" · ") if ": " in warning["title"] else []
    ops = {}
    title = f"{config['write']['warning']}: {' · '.join(dict.fromkeys(named + steps))}"
    plan_update(ops, warning, title=title, notes=with_block(warning["notes"], block), completed=False)
    return "update", ops[warning["id"]]


def update_health_item(op, plan, dry_run):
    if dry_run:
        print("update " + json.dumps(op, ensure_ascii=False))
    else:
        run_reminders("update", *chess_lists(plan), stdin=json.dumps([op], ensure_ascii=False))


def write_health_warning(problems, items, today, clock, plan, config, dry_run):
    try:
        kind, data = health_change(problems, items, today, clock, config)
        if kind == "add":
            row = data + (plan["lists"]["general"],)
            if dry_run:
                print("add " + " | ".join(row))
            else:
                add_items(plan, [row])
        elif kind == "update":
            update_health_item(data, plan, dry_run)
    except Exception as exc:
        return f"failed ({exc})"
    return kind


def route_health(problems, today, clock, plan, config, dry_run):
    warning = [p for p in problems if p["step"] not in WEEKLY_HEALTH_STEPS]
    weekly = [p for p in problems if p["step"] in WEEKLY_HEALTH_STEPS]
    item = weekly_verdict = "none"
    if not problems:
        return item, weekly_verdict
    try:
        lists = chess_lists(plan)
        items = load_close_items(lists)
        target = weekly_item(items, today, plan) if weekly else None
    except Exception as exc:
        failed = f"failed ({exc})"
        return failed if warning else "none", failed if weekly else "none"

    if target:
        if warning and not dry_run:
            item = write_health_warning(warning, items, today, clock, plan, config, dry_run)
            warning = []
        try:
            items = load_close_items(lists)
            target = weekly_item(items, today, plan)
        except Exception as exc:
            target = None
            weekly_verdict = f"failed ({exc})"
    if weekly and not target and weekly_verdict == "none":
        warning = problems
        weekly_verdict = "missing"
    if dry_run:
        existing = warning_item(items, today, config)
        for line in health_lines(warning):
            print(f"route warning item {existing['id'] if existing else 'new'} {today}: {line}")
        if target:
            for line in health_lines(weekly):
                print(f"route weekly check item {target['id']} {target['day']}: {line}")
    if warning:
        item = write_health_warning(warning, items, today, clock, plan, config, dry_run)
    if target:
        try:
            notes = target["notes"]
            block = health_block(weekly, notes, today, clock, config)
            if not block:
                return item, "already"
            update_health_item({"id": target["id"], "body": with_block(notes, block)}, plan, dry_run)
            weekly_verdict = "update"
        except Exception as exc:
            weekly_verdict = f"failed ({exc})"
    return item, weekly_verdict


def report_health(today, entries, dry_run, plan, config, *, source):
    try:
        saved = load_json(HEALTH_PATH, None)
    except (OSError, ValueError):
        saved = None
    offset = saved.get("lock_offset", 0) if isinstance(saved, dict) else 0
    end = None
    skipped = {}
    if not dry_run and source == "close_day" and os.path.exists(LOG_PATH):
        end = os.path.getsize(LOG_PATH)
        if type(offset) is not int or not 0 <= offset <= end:
            offset = 0
        skipped = dict.fromkeys(line for _, line in run_entries(LOG_PATH, offset) if LOCK_SKIPPED.fullmatch(line))
        entries = [(stamp, line) for stamp, line in entries if line not in skipped]
        entries.extend((None, line) for line in skipped)
    problems = health_problems(entries, today, config)
    started = next((stamp for stamp, _ in entries if stamp), None)
    clock = f" {started:%H:%M}" if started else ""
    item, weekly = route_health(problems, today, clock, plan, config, dry_run)
    if source == "ingest" and item.startswith("failed"):
        item = "failed"
    section = {"problems": problems, "item": item, "weekly": weekly, "lines": [message for _, message in entries]}
    if end is not None and not item.startswith("failed"):
        offset = end
    sources = saved.get("sources") if isinstance(saved, dict) and saved.get("today") == today.isoformat() else None
    if not isinstance(sources, dict) or any(
        not isinstance(entry, dict) or not isinstance(entry.get("problems"), list) for entry in sources.values()
    ):
        sources = {}
    if not dry_run and source in sources and item not in ("add", "update") and weekly not in ("add", "update"):
        previous = dict(sources[source])
        previous.pop("at", None)
        for key in ("item", "weekly"):
            if section[key] == "already" and previous.get(key) in ("add", "update"):
                previous[key] = "already"
        if previous == section and not skipped:
            return item
    at = datetime.datetime.now(config["timezone"]).isoformat(timespec="seconds")
    sources[source] = dict(at=at, **section)
    all_problems = [p for entry in sources.values() for p in entry["problems"]]
    steps = " · ".join(dict.fromkeys(problem["step"] for problem in all_problems))
    line = f"health: {len(all_problems)} problem(s): {steps}" if all_problems else "health: ok"
    if item != "none":
        line += f"; warning item {item}"
    if weekly != "none":
        line += f"; weekly check item {weekly}"
    if dry_run:
        print(line)
        return
    health = dict(at=at, today=today.isoformat(), ok=not all_problems, problems=all_problems, sources=sources)
    if offset:
        health["lock_offset"] = offset
    save_json(HEALTH_PATH, health)
    log(line)
    return item


def load_close_inputs(plan):
    state = load_json(STATE_PATH, {})
    lists = chess_lists(plan)
    items = load_close_items(lists)
    original = {i["id"]: dict(i) for i in items}
    return state, lists, items, original


def all_attack_lessons(lessons):
    return {key: tasks for key, tasks in lessons.items() if key.startswith(f"{ALL_ATTACK_COURSE}/")}


def all_attack_error(result, seen):
    if result.get("allAttackError"):
        return result["allAttackError"]
    counts = result.get("allAttack")
    if not isinstance(counts, dict) or len(counts) != ALL_ATTACK_LESSONS or counts != all_attack_lessons(counts):
        return "incomplete course 26 readout"
    found = {key: set(ids) for key, ids in seen.items()}
    batch = set()
    for solve in result["new"]:
        if solve["course"] != ALL_ATTACK_COURSE:
            continue
        if (not {"id", "lesson", "progress"} <= solve.keys() or solve["id"] in batch
                or not isinstance(solve["progress"], (int, float))
                or (solve["progress"] < DECK_SCORE and not solve.get("task"))):
            return "invalid course 26 solves"
        batch.add(solve["id"])
        key = task_key(ALL_ATTACK_COURSE, solve["lesson"])
        found.setdefault(key, set()).add(solve["id"])
    if found.keys() - counts.keys() or any(len(found.get(key, ())) != count for key, count in counts.items()):
        return "incomplete course 26 solves"
    return None


def check_ck_readout(args, today, readout_day, plan, config, items, ops, *, puzzle_progress, failed_modes=None):
    result, reason = load_ck_result(os.path.abspath(args.ck), readout_day, config["timezone"])
    snapshot = load_json(CK_SNAPSHOT_PATH, None)
    if result and snapshot is None:
        if args.dry_run:
            print("ck: no ck_snapshot.json, dry-run treats every reported solve as new")
            snapshot = {"lessons": {}}
        else:
            result, reason = None, "ck_snapshot.json missing"
    if not result:
        return [f"ck: skipped ({reason}), Chess King items neither checked nor moved"], None, [], {}, []

    extras = []
    credits = {}
    tracker = load_json(CK_ATTEMPTS_PATH, None) or {"seen": lesson_ids(snapshot["lessons"]), "attempts": []}
    misses = load_json(CK_MISSES_PATH, [])
    known = known_tasks(snapshot)
    mate_error = mate_read_error(result)
    seeded = not MATE_LESSON_KEYS.isdisjoint(snapshot["lessons"])
    if mate_error is not None:
        result["new"] = [s for s in result["new"] if not is_mate_defense(s)]
    fresh_mate = {task_key(s["course"], s["id"]): s for s in result["new"]
                  if is_mate_defense(s) and task_key(s["course"], s["id"]) not in known}
    seen = all_attack_lessons(tracker["seen"])
    seeded_attack = len(all_attack_lessons(snapshot["lessons"])) == ALL_ATTACK_LESSONS
    error = all_attack_error(result, seen if seeded_attack else {})
    baseline = not error and not seeded_attack
    report = []
    if error or baseline:
        items = [item for item in items if not is_all_attack(item, config)]
        if error:
            result["new"] = [s for s in result["new"] if s["course"] != ALL_ATTACK_COURSE]
            report.append(f"ck-attack: not read ({error})")
        else:
            for key in result["allAttack"]:
                snapshot["lessons"][key] = {}
            for solve in result["new"]:
                if solve["course"] == ALL_ATTACK_COURSE:
                    snapshot["lessons"][task_key(ALL_ATTACK_COURSE, solve["lesson"])][str(solve["id"])] = solve["progress"]
            report.append(f"ck-attack: absorbed {sum(result['allAttack'].values())} baseline solve(s)")
    report += explain_answers(result["new"])
    lines, ahead = check_chess_king(plan, result, snapshot, items, ops, today, config, extras=extras, credits=credits)
    ahead["skip_all_attack"] = bool(error or baseline)
    report += lines
    day = today - datetime.timedelta(days=1)
    titles = slot_title(plan, day, MATE_DEFENSE_TEXT)
    item = min((i for i in items if i["day"] == day and i["title"] in titles and not is_paused(i, config)),
               key=stream_order, default=None)
    if mate_error is not None or not seeded:
        if failed_modes is not None:
            failed_modes.add(MATE_DEFENSE_TEXT)
        if mate_error is None:
            for key in MATE_LESSON_KEYS:
                tasks = snapshot["lessons"].setdefault(key, {})
                tracker["seen"][key] = list(tasks)
            report.append(f"ck-mate: not seeded, absorbed {len(fresh_mate)}")
        elif item:
            report.append(f"ck-mate: not read ({mate_error})")
    elif item:
        tasks = mate_tasks(tracker, fresh_mate, day)
        verdict, lines = mate_summary(tasks, result.get("themes") or {}, config)
        if puzzle_progress is None and verdict == "partial":
            verdict = "below_threshold"
        verdict = settle_puzzle(item, ops, day, verdict, lines, config, puzzle_progress)
        report.append(f"ck-mate: {day_label(day)} {item['title']} -> {verdict} ({len(tasks)}/{QUIZ_GOAL} solved)")
        for key in fresh_mate:
            credits[key] = (item, None)
    elif fresh_mate:
        report.append(f"ck-mate: {len(fresh_mate)} solve(s) on {day_label(day)}, no item")
    start = len(tracker["attempts"])
    report += track_ck(result, tracker, misses, snapshot, day, credits=credits, config=config, baseline=baseline)
    if error:
        for key in all_attack_lessons(tracker["seen"]).keys() - seen.keys():
            del tracker["seen"][key]
        tracker["seen"].update(seen)
    extra_attempts = []
    for attempt in tracker["attempts"][start:]:
        key = task_key(attempt["course"], attempt["task_id"])
        if attempt["item_id"] is None and key in credits:
            item, _ = credits[key]
            extra_attempts.append(((item["title"], item["notes"]), attempt))
    return report, ahead, extras, {CK_SNAPSHOT_PATH: snapshot, CK_ATTEMPTS_PATH: tracker, CK_MISSES_PATH: misses}, extra_attempts


def changed_close_items(lists, original, ops, ahead):
    fresh = {i["id"]: i for i in load_close_items(lists)}
    watched = BACKUP_FIELDS + ("completed", "completed_at")
    changed = {key: fresh.get(key) for key, before in original.items()
               if key not in fresh or any(fresh[key].get(field) != before.get(field) for field in watched)}
    changed.update((key, fresh[key]) for key in fresh.keys() - original.keys())
    skipped = set()
    for key in changed:
        if "newDate" in ops.get(key, {}):
            del ops[key]
            ahead["openings"].remove(original[key]["day"])
            skipped.add(key)
    return fresh, changed, skipped


def drop_skipped(ops, skipped):
    for key in skipped:
        ops.pop(key, None)
    return [f"skipped: {len(skipped)} item(s) changed during the close"] if skipped else []


def print_close_changes(ops, additions, extras):
    for change in ops.values():
        print("update " + json.dumps(change, ensure_ascii=False))
    for row in additions:
        print("add " + " | ".join(row))
    for row in extras:
        print("add completed " + " | ".join(row))


def update_close_items(plan, lists, items, ops, extras):
    if ops:
        run_reminders("update", *lists, stdin=json.dumps(list(ops.values()), ensure_ascii=False))
    return add_completed(plan, items, extras) if extras else []


def save_close_progress(state, additions, ck_files, config, made, extra_attempts):
    ids = {(item["title"], item["notes"]): item["id"] for item in made}
    for key, attempt in extra_attempts:
        attempt["item_id"] = ids.get(key)
    carry = state["carry"]
    pending = {}
    for date, title, notes, _ in additions:
        stream = stream_of({"day": datetime.date.fromisoformat(date), "title": title}, config)
        pending.setdefault(stream, []).append({"name": title, "body": notes})
    for stream, entries in pending.items():
        carry.setdefault(stream, [])[:0] = entries
    save_json(STATE_PATH, state)
    for path, data in ck_files.items():
        save_json(path, data)
    return pending


def add_pending_items(plan, state, additions, pending):
    if additions:
        add_items(plan, additions)
        for stream, entries in pending.items():
            del state["carry"][stream][:len(entries)]
        save_json(STATE_PATH, state)


def close(args, today, plan, config):
    state, lists, items, original = load_close_inputs(plan)
    days = unclosed_days(plan, state, items, today)
    ops = {}
    failed_modes = set()
    puzzle_progress = {}
    no_target_ids = set()
    report = check_puzzles(plan, state, items, ops, today, config, failed_modes, puzzle_progress, no_target_ids)
    report += check_games(plan, state, items, ops, today, config)
    lines, ahead, extras, ck_files, extra_attempts = check_ck_readout(
        args, today, today, plan, config, items, ops, puzzle_progress=puzzle_progress, failed_modes=failed_modes
    )
    if ahead is None:
        failed_modes.add(MATE_DEFENSE_TEXT)
    report += lines
    closing_day = today - datetime.timedelta(days=1)
    closed_days = [day for day in days if day.isoformat() <= (state.get("closed_through") or "")]
    fresh, changed, skipped = changed_close_items(lists, original, ops, ahead)
    additions = []
    openings = move_done_ahead(plan, items, ops, today, config, changed)
    report += shift_streams(plan, state, items, ops, additions, today, ahead, config, changed, skipped, openings)
    daily_deletions, left_open = settle_undone(plan, closed_days, items, ops, config, failed_modes, changed, skipped, no_target_ids)
    skipped_lines = drop_skipped(ops, skipped)
    report += backup_deletions(ops, original, daily_deletions, args.dry_run, puzzle_progress)
    report += left_open
    report += skipped_lines
    kept = changed.keys() - ops.keys()
    items = [i for i in items if i["id"] not in kept] + [i for key, i in fresh.items() if key in kept]
    study = load_json(STUDY_LOG_PATH, [])
    if args.dry_run:
        report += log_study(config, items, study, closing_day)
        print_close_changes(ops, additions, extras)
    else:
        prune_slots(state, items, today)
        made = update_close_items(plan, lists, items, ops, extras)
        items.extend(made)
        report += log_study(config, items, study, closing_day)
        pending = save_close_progress(state, additions, ck_files, config, made, extra_attempts)
        save_json(STUDY_LOG_PATH, study)
        add_pending_items(plan, state, additions, pending)
    report.append(ck_deck_report(ck_files.get(CK_MISSES_PATH), dry_run=args.dry_run))
    if not args.dry_run:
        for line in report:
            log(line)
    fill = fill_horizon(plan, state, items, today, args.dry_run, config, additions)
    if args.dry_run:
        for line in report + [fill]:
            print(line)
        return report + [fill]
    save_json(STATE_PATH, state)
    log(fill)
    return report + [fill]


def close_context(today=None):
    plan = load_json(PLAN_PATH, None)
    config = settings(plan)
    today = datetime.date.fromisoformat(today) if today else training_day(datetime.datetime.now(config["timezone"]), config)
    return plan, config, today


def missing_games(events, days, items, games_list, config):
    progress = load_json(INGEST_PATH, {})
    seen = set()
    missing = []
    for event in events:
        if event["topic"] != "chesscom.games":
            continue
        payload = event["payload"]
        day = training_day(datetime.datetime.fromtimestamp(payload["end_time"], config["timezone"]), config)
        key = day, payload["url"]
        if day not in days or key in seen:
            continue
        seen.add(key)
        matches = game_items(items, games_list, day, payload["url"])
        if len(matches) == 1 and matches[0]["completed"]:
            item = matches[0]
            entry = progress.get(event["key"], {})
            recorded = entry.get("day") == day.isoformat() and entry.get("item_id") == item["id"]
            if entry.get("status") != "done" or recorded:
                if block_marker(config, "result", day, " auto-checked") not in item["notes"].splitlines():
                    continue
        missing.append((day, event))
    return sorted(missing, key=lambda pair: pair[1]["payload"]["end_time"])


def catchup_game(event, deadline):
    if time.monotonic() >= deadline:
        return "skipped: time budget"
    step = "pgrep"
    try:
        check = subprocess.run(("pgrep", "-f", INGEST_PATTERN), capture_output=True, text=True)
        if check.returncode == 0:
            return "skipped: ingest running"
        if check.returncode != 1:
            return f"failed: pgrep (exit {check.returncode})"
        step = "pending"
        with open(CATCHUP_PENDING_PATH, "w", encoding="utf-8") as f:
            print(json.dumps(event, ensure_ascii=False), file=f)
        step = "ingest"
        done = subprocess.run(
            INGEST_COMMAND + (CATCHUP_PENDING_PATH, "--close"), cwd=INSIGHTS_DIR, capture_output=True, text=True
        )
    except OSError:
        return f"failed: {step} (exit 1)"
    try:
        summary = json.loads(done.stdout)
        failure = summary.get("failure")
        if failure:
            return f"failed: {failure['step']} (exit {failure['exit']})"
        if done.returncode == 0:
            if summary.get("skipped") in ("battery", "ingest running", "already done"):
                return "skipped: " + summary["skipped"]
            game, = summary["games"]
            if game["status"] == "deferred":
                return "skipped: deferred"
            action = game["reminders"]["action"]
            if action == "existing":
                return "skipped: already ticked"
            if action in ("slot", "extra", "upgrade"):
                return "noted"
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return f"failed: ingest (exit {done.returncode or 1})"


@contextlib.contextmanager
def ingest_lock(writer=None, *, dry_run=False):
    if dry_run:
        yield True
        return
    folder = os.path.dirname(INGEST_PATH)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "ingest.lock"), "w") as lock:
        start = time.monotonic()
        waited = False
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not writer:
                    yield False
                    return
                elapsed = time.monotonic() - start
                if elapsed >= LOCK_TIMEOUT:
                    action = "continuing" if writer == "close_day apply" else "skipped"
                    log(f"{writer}: ingest lock held > 12 min (waited {elapsed:.0f}s), {action}")
                    yield False
                    return
                waited = True
                time.sleep(min(1, LOCK_TIMEOUT - elapsed))
        if waited:
            log(f"{writer}: waited {time.monotonic() - start:.0f}s for ingest lock")
        yield True


def catchup(args):
    deadline = time.monotonic() + 5 * 60
    plan, config, today = close_context()
    poll = subprocess.run(POLL_COMMAND, capture_output=True, text=True)
    if poll.returncode == 1:
        return
    poll.check_returncode()
    events = (json.loads(line) for line in poll.stdout.splitlines() if line.strip())
    state, _, items, _ = load_close_inputs(plan)
    days = set(unclosed_days(plan, state, items, today))
    entries = []
    for day, event in missing_games(events, days, items, plan["lists"]["games"], config):
        prefix = f"catchup: {day} {event['payload']['url']}: "
        if args.dry_run:
            print(prefix + "would run ingest.py --close")
            continue
        line = prefix + catchup_game(event, deadline)
        log(line)
        entries.append((None, line))
    if entries:
        report_health(today, entries, False, plan, config, source="catchup")


def apply(args):
    start = os.path.getsize(LOG_PATH) if os.path.exists(LOG_PATH) else 0
    with ingest_lock("close_day apply", dry_run=args.dry_run):
        plan, config, today = close_context(args.today)
        try:
            lines = close(args, today, plan, config)
        except Exception as exc:
            if not args.dry_run:
                entries = run_entries(LOG_PATH, start) + [(None, f"close_day apply error: {exc}")]
                report_health(today, entries, False, plan, config, source="close_day")
            raise
        entries = [(None, line) for line in lines] if args.dry_run else run_entries(LOG_PATH, start)
        report_health(today, entries, args.dry_run, plan, config, source="close_day")


def ck_now(args):
    def check_time():
        now = datetime.datetime.now()
        if datetime.time(2, 45) <= now.time() < datetime.time(3, 45):
            print("ck-now: refusing because the nightly close may be running")
            sys.exit(1)
        return now

    check_time()
    with ingest_lock("ck-now", dry_run=args.dry_run) as locked:
        if locked:
            apply_ck(args, check_time())


def apply_ck(args, now):
    plan = load_json(PLAN_PATH, None)
    config = settings(plan)
    closing_day = training_day(now, config)
    today = closing_day + datetime.timedelta(days=1)
    readout_day = now.astimezone(config["timezone"]).date()
    state, lists, items, original = load_close_inputs(plan)
    ops = {}
    report, ahead, extras, ck_files, extra_attempts = check_ck_readout(
        args, today, readout_day, plan, config, items, ops, puzzle_progress=None
    )
    write_line = print if args.dry_run else log
    if ahead is None:
        write_line(report[0])
        sys.exit(1)
    fresh, changed, skipped = changed_close_items(lists, original, ops, ahead)
    rounds = [
        item for item in items
        if stream_of(item, config) == CK_CARRY and (item["completed"] or item["day"] >= today)
    ]
    additions = []
    report += shift_streams(plan, state, rounds, ops, additions, today, ahead, config, changed, skipped)
    report += drop_skipped(ops, skipped)
    print_close_changes(ops, additions, extras)
    if not args.dry_run:
        made = update_close_items(plan, lists, fresh.values(), ops, extras)
        pending = save_close_progress(state, additions, ck_files, config, made, extra_attempts)
        add_pending_items(plan, state, additions, pending)
    report.append(ck_deck_report(ck_files[CK_MISSES_PATH], dry_run=args.dry_run))
    for line in report:
        write_line(line)


def render_snippet(full, known, ranges, misses, attack_chapters=(), attack_cache=None):
    return (
        CK_SNIPPET.replace("__FULL__", json.dumps(full))
        .replace("__KNOWN__", json.dumps(known))
        .replace("__RANGES__", json.dumps(ranges))
        .replace("__MISSES__", json.dumps(misses))
        .replace("__DECK_SCORE__", json.dumps(DECK_SCORE))
        .replace("__ATTACK_COURSE__", json.dumps(ATTACK_COURSE))
        .replace("__ALL_ATTACK__", json.dumps(dict(course=ALL_ATTACK_COURSE, chapters=ALL_ATTACK_CHAPTERS, lessons=ALL_ATTACK_LESSONS)))
        .replace("__MATE_DEFENSE_LESSONS__", json.dumps(list(MATE_DEFENSE_LESSONS.items())))
        .replace("__ATTACK_CHAPTERS__", json.dumps(attack_chapters))
        .replace("__ATTACK_CACHE__", json.dumps(attack_cache or {}))
    )


def pending_misses(snapshot, misses):
    saved = {miss["id"] for miss in misses}
    pending = []
    for lesson, tasks in sorted(snapshot["lessons"].items(), key=lambda pair: natural_key(pair[0])):
        course, lesson_id = (int(part) for part in lesson.split("/"))
        for task_id, progress in sorted(tasks.items(), key=lambda pair: int(pair[0])):
            if progress < DECK_SCORE and f"ck-{course}-{task_id}" not in saved:
                pending.append([course, lesson_id, int(task_id)])
    return pending


def prepare_misses(snapshot, limit):
    pending = pending_misses(snapshot, load_json(CK_MISSES_PATH, []))
    if not pending:
        print("misses: nothing left to fetch")
        return
    os.makedirs(os.path.dirname(CK_MISSES_SNIPPET_PATH), exist_ok=True)
    with open(CK_MISSES_SNIPPET_PATH, "w", encoding="utf-8") as f:
        f.write(render_snippet(False, {}, [], pending[:limit]))
    print(f"{CK_MISSES_SNIPPET_PATH} ({min(limit, len(pending))} of {len(pending)} misses)")


def prepare(args):
    plan = load_json(PLAN_PATH, None)
    snapshot = load_json(CK_SNAPSHOT_PATH, None)
    if snapshot is None and not args.full:
        raise RuntimeError("ck_snapshot.json missing: run prepare --full, run the snippet, then snapshot <json>")
    if args.misses:
        prepare_misses(snapshot, args.limit)
        return
    config = settings(plan)
    items = load_items(chess_lists(plan))
    today = datetime.date.today()
    lookback = today - datetime.timedelta(days=LOOKBACK_DAYS)
    spans = {}
    for item in tracked_ranges(items, today, config):
        span = defense_range(item, config)
        spans[span] = spans.get(span, False) or needs_result(item, lookback, config)
    ranges = [
        {"course": DEFENSE_COURSE, "lesson": DEFENSE_LEVEL_LESSONS[span[0]], "from": span[1], "to": span[2], "lines": lines}
        for span, lines in sorted(spans.items())
    ]
    tracker = load_json(CK_ATTEMPTS_PATH, None)
    known = {} if args.full else lesson_ids(tracker["seen"] if tracker else snapshot["lessons"])
    if not args.full and len(all_attack_lessons(snapshot["lessons"])) != ALL_ATTACK_LESSONS:
        for key in all_attack_lessons(known):
            del known[key]
    chapters = sorted(chapter_names(PLANS_DIR))
    pool = (snapshot or {}).get("pool") or {}
    attack = pool.get("attack") or {}
    os.makedirs(os.path.dirname(CK_SNIPPET_PATH), exist_ok=True)
    with open(CK_SNIPPET_PATH, "w", encoding="utf-8") as f:
        f.write(render_snippet(args.full, known, ranges, [], chapters, attack.get("lessons", {})))
    print(CK_SNIPPET_PATH)


def save_snapshot(args):
    result = load_snippet_result(os.path.abspath(args.json))
    if not isinstance(result, dict) or not result.get("ok") or not result.get("full"):
        raise RuntimeError(f"{args.json} is not a successful prepare --full result")
    snapshot = {"at": result["at"], "lessons": result["lessons"]}
    previous = load_json(CK_SNAPSHOT_PATH, {}) or {}
    attack = all_attack_lessons(snapshot["lessons"])
    if attack and len(attack) != ALL_ATTACK_LESSONS:
        raise RuntimeError("incomplete course 26 snapshot")
    if not attack:
        snapshot["lessons"].update(all_attack_lessons(previous.get("lessons", {})))
        if result.get("allAttackError"):
            log(f"ck-attack: not read ({result['allAttackError']})")
    elif len(all_attack_lessons(previous.get("lessons", {}))) != ALL_ATTACK_LESSONS:
        tracker = load_json(CK_ATTEMPTS_PATH, None)
        if tracker:
            tracker["seen"].update(lesson_ids(attack))
            save_json(CK_ATTEMPTS_PATH, tracker)
    if "pool" in previous:
        snapshot["pool"] = previous["pool"]
    save_json(CK_SNAPSHOT_PATH, snapshot)
    total = sum(len(tasks) for tasks in result["lessons"].values())
    log(f"snapshot: {total} solved tasks in {len(result['lessons'])} lessons")


def import_misses(args):
    result = load_snippet_result(os.path.abspath(args.json))
    if not isinstance(result, dict) or not result.get("ok") or "misses" not in result:
        raise RuntimeError(f"{args.json} is not a successful prepare --misses result")
    misses = load_json(CK_MISSES_PATH, [])
    attempts = load_json(CK_ATTEMPTS_PATH, {"attempts": []})["attempts"]
    added = merge_misses(result, load_json(CK_SNAPSHOT_PATH, {"lessons": {}}), attempts, misses)
    save_json(CK_MISSES_PATH, misses)
    log(f"misses: {added} imported, {len(result.get('failed') or [])} could not be fetched, {len(misses)} in ck_misses.json")
    log(ck_deck_report(misses))


def backfill_study(args):
    plan = load_json(PLAN_PATH, None)
    config = settings(plan)
    entries = load_json(STUDY_LOG_PATH, [])
    latest = training_day(datetime.datetime.now(config["timezone"]), config)
    days = {datetime.date.fromisoformat(day) for day in args.day}
    lines = log_study(config, load_items(chess_lists(plan)), entries, latest, days, set(args.kind))
    if args.dry_run:
        for line in lines:
            print(line)
        return
    save_json(STUDY_LOG_PATH, entries)
    for line in lines:
        log(line)


def print_ck_weekly(args):
    print(json.dumps(ck_weekly(load_json(CK_ATTEMPTS_PATH, {"attempts": []})["attempts"]), ensure_ascii=False, indent=2))


def print_ck_deck(args):
    print(ck_deck_report(dry_run=args.dry_run))


COMMANDS = {
    "prepare": prepare,
    "snapshot": save_snapshot,
    "misses": import_misses,
    "catchup": catchup,
    "apply": apply,
    "ck-now": ck_now,
    "study-log": backfill_study,
    "ck-weekly": print_ck_weekly,
    "ck-deck": print_ck_deck,
}


def parse_args():
    parser = argparse.ArgumentParser(prog="close_day.py")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    modes = prepare_parser.add_mutually_exclusive_group()
    modes.add_argument("--full", action="store_true")
    modes.add_argument("--misses", action="store_true")
    prepare_parser.add_argument("--limit", type=int, default=MISS_BATCH)
    commands.add_parser("snapshot").add_argument("json")
    commands.add_parser("misses").add_argument("json")
    study_parser = commands.add_parser("study-log")
    study_parser.add_argument("--dry-run", action="store_true")
    study_parser.add_argument("--day", action="append", default=[])
    study_parser.add_argument("--kind", action="append", default=[])
    commands.add_parser("ck-weekly")
    commands.add_parser("ck-deck").add_argument("--dry-run", action="store_true")
    commands.add_parser("catchup").add_argument("--dry-run", action="store_true")
    for name in ("apply", "ck-now"):
        command = commands.add_parser(name)
        command.add_argument("--dry-run", action="store_true")
        if name == "apply":
            command.add_argument("--today")
        command.add_argument("--ck", default=CK_RESULT_PATH)
    args = parser.parse_args()
    if args.command == "apply" and args.today and not args.dry_run:
        parser.error("--today is only allowed with --dry-run")
    return args


if __name__ == "__main__":
    arguments = parse_args()
    try:
        COMMANDS[arguments.command](arguments)
    except Exception as exc:
        if getattr(arguments, "dry_run", False):
            print(f"error: {exc}")
        else:
            log(f"close_day {arguments.command} error: {exc}")
        sys.exit(1)
