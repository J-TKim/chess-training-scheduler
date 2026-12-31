# Chess training scheduler

Keep a rolling chess practice plan in Apple Reminders. Python fills the coming week and closes the previous training day at a configurable boundary, 03:00 in the example. A small Swift command handles Reminders access on macOS.

This project is not affiliated with or endorsed by Chess.com.

## Set up

Use macOS 14 or later, the Swift compiler from the Xcode command line tools, and Python 3.9 or later with time zone data. The scheduler uses the Python standard library. The board integration also needs `uv` and a separate Chess Coach Board checkout.

From the scheduler folder, build the CLI and make a local plan on first use.

~~~sh
swiftc -O reminders.swift -o reminders
cp plan.example.json plan.json
~~~

1. Edit the list titles in `plan.json` and create those lists in Reminders. Give each list a unique title across all accounts. Put every list you want excluded in `protected_lists`. An overlap with the plan stops the operation.
2. Set the time zone, username, and practice material. Replace the sample video links. The example uses UTC. Use the Mac's local zone for consistent calendar dates, log times, and the overnight job.
3. Preview the upcoming days. Grant the CLI access to Reminders when macOS prompts you. Check the dates, list names, and notes before adding the items.

~~~sh
python3 add_days.py --dry-run
python3 add_days.py
~~~

`add_days.py` fills missing dates from tomorrow through the horizon. A single dated item in any scheduled list counts as that date being present. Editing a template affects future fills. Existing dates keep their items.

## Plan settings

The example schedules a pair of videos while the queue lasts, rapid games, two Saturday book sections, a Sunday lesson and one Sunday Chess King round. The other queues and drill texts are available when you add their slots. There are no daily recap items.

| Key | Example or default | What it controls |
| --- | --- | --- |
| lists | general, chess_king, videos, study, games, puzzles | Maps each category to an exact list title. General receives warnings. |
| protected_lists | Reminders and Family in the example | List titles the scheduler must leave alone. Keep the array in your plan. |
| group | Chess | Optional label for organizing the lists by hand. The scheduler leaves groups alone. |
| horizon_days | 7 | Number of future dates to maintain. |
| timezone, day_start_hour | UTC, 3 | IANA time zone and first hour of each training day. |
| chess_com_user | example_player | Player for the public rapid game archive. |
| clock_time_control, clock_checkpoints | `900+10` and `[[10,14],[20,10],[30,6],[40,3]]` | Show target minutes left at each move for that time control. All standard rapid games count. |
| partial_min_share | 1.0 in the example, 0 if omitted | Fraction of a known drill target needed for partial completion. 1.0 requires the entire target for an automatic tick. |
| done_ahead_streams | All six study queues in the example, empty if omitted | Streams whose early completions move to the actual training day and pull later work forward. |
| paused_slots | Three earlier board slots in the example | Recognize older reminders during the close without adding them to new days. |
| course_8_after_ect_2 | true in the example, off if omitted | Include course 8 between courses 26 and 99 in the attack order. |
| templates | weekday, saturday, sunday | Ordered slots for each kind of day. A slot has a queue or a name and body. |
| texts | Named instructions | A body beginning with @ expands the matching entry. |
| queues, fallback | Named queues and one fallback per queue | Take carried work first, then the next entry, then the fallback. An items array puts several reminders in one slot. |
| markers | English strings or arrays | Match titles, parse notes and write result blocks. The first form is used for new text. Keep the formatting fields in braces. |

The streams are `commute_video`, `weekday_lesson`, `sat_lesson`, `sat_course`, `sat_book` and `sun_lesson`. Keep the title prefixes in sync with `markers` so that unfinished work goes to the right queue. A slot's optional `category` defaults to `general`. Its `aliases` array accepts old titles. Omit `weekdays` to fill every day in that template, or use day numbers from Monday (0) through Sunday (6).

Use [plan.example.json](plan.example.json) as the starting point. The scripts do not merge missing settings from the example. The following keys are under `markers`.

| Keys | How they are used |
| --- | --- |
| warning, problem, principles | Find warnings, identify health notes and collect study takeaways. |
| result, progress, ahead, done_ahead, carried, override, paused | Recognize or write status blocks and manual changes. The plan also retains game_note_header for compatibility. |
| video, lesson, sun_lesson, course, book | Match titles to study streams. |
| chess_king, ck_attack, ck_mixed, ck_range, ck_tasks, ck_left | Recognize Chess King rounds, task counts, remaining tasks and defense ranges. |
| why, topup_why, average_score, chapter, difficulty | Read the round instructions and distinguish them from planning notes. |

### Add board drills and mate defense

Add the first object to each template where you want one board reminder. Add the second to the weekday and Sunday templates for separate Mate defense practice on Monday, Wednesday, Friday and Sunday. Its two aliases recognize earlier titles, including items still in Puzzles.

~~~json
[
  {"name": "Chess Coach Board drills", "body": "@board_drills", "category": "puzzles"},
  {"name": "Chess King: Mate defense 10 tasks", "aliases": ["Mate defense ×10", "Simple Defense mate ×10"], "body": "@ck_mate_defense", "category": "chess_king", "weekdays": [0, 2, 4, 6]}
]
~~~

Open Today on Chess Coach Board and do all five drills before Chess King. The close writes one result with a line for each part, in this order.

| Drill | Board mode | Daily target |
| --- | --- | --- |
| Tactic or not? | `scan` | Ten cards or the number served if fewer. |
| Safety | `safety` | Ten cards or the number served if fewer. |
| From your games | `deck` | All reviews due plus the new cards in the day's queue. |
| Endgames | `endgame` | Ten cards or the number served if fewer. |
| Line vision | `lines` | Ten cards or the number served if fewer. |

For an automatic tick, reach `partial_min_share` in each nonempty part. A queue with zero cards counts as nothing due. Five empty queues alone earn no tick. If a readout fails, the reminder stays in place. For an unfinished drill removed at close, check the daily backup for progress.

Keep `Tactic or not? ×10` (formerly `Forcing scan ×10`), `Safety check ×10` and `Mistake review` in `paused_slots` to recognize older reminders. The close skips scoring items marked with a `[Paused · …]` line. Mate defense gets its own result from Chess King. For a Sunday planning reminder, use `{"name":"Weekly check","body":"@weekly_check","category":"general"}`.

### Problems from books

The example's Saturday book sections are ordinary study items. To check work on the board, use one of these exact title forms. Match the chapter name to the board and use a hyphen or an en dash between numbers.

| Example title | What the close counts |
| --- | --- |
| `Lesson: Chess Coach Board · Books, Short Endings (problems 11–20 of 30)` | The first try at each problem in the range, even across several days. A finished range can earn an early tick. |
| `Lesson: Chess Coach Board · Books, Short Endings (the missed ones again)` | Problems whose last try before the training day was wrong. Retry up to ten distinct problems that day. A chapter with every problem solved on its latest try is already done. |
| `Extra: Book re-solve · problems you missed: 4-1, 4-2, 5-12` | The first try that day at each listed number found on the board. |

The close reads `python -m server.insights attempts --mode books` from the board. A complete set of attempts earns the tick even if some answers were wrong. An unfinished lesson moves with other lessons. If the board cannot supply the records, the close leaves the affected past lessons in place.

## Paths and integrations

The close and the offline tests both work without the optional insights checkout, which is a separate private project.

The following environment variables are optional. Paths accept a leading tilde. Set overrides in the job's environment as well as your shell.

| Variable | Default when unset | Purpose |
| --- | --- | --- |
| CHESS_SCHEDULER_DIR | Folder containing the Python scripts | Location of the CLI, local plan, generated snippets, state, log and backups. |
| CHESSCOM_USERNAME | chess_com_user in the plan | A nonblank value overrides the plan after trimming spaces. |
| CHESS_INSIGHTS_DIR | chess-insights beside the scheduler folder | Insights checkout where `catchup` runs `ingest.py`. |
| CHESS_INSIGHTS_HOME | CHESS_INSIGHTS_DIR | Data root for `data/ingest.json`, `data/ingest.lock` and weekly plans in `data/plans/`. |
| CHESS_EVENTS_BIN | chess-events on PATH | Executable from chess-event-log used by `catchup`. |
| ANALYSIS_PROJECT | chess-coach-board beside the scheduler folder | Board checkout passed to uv run --project. |
| UV | uv on PATH | Executable name or path, useful in a scheduled job. |

The scheduler sets `CHESS_DAY_START_HOUR` from the plan's `day_start_hour` each time it requests attempts. The board supplies `python -m server.insights attempts --mode MODE` for the five modes above and `books`, and `python -m server.insights explain --batch` for move explanations. The scheduler reads local attempts and daily queue sizes. It keeps Chess King misses in `ck_misses.json` and leaves the board's cards alone.

In optional weekly plans, `rounds` and `topups` map each `marker` to a `chapter`. The `chapters` object maps chapter numbers to `title` and `instruction` templates and an optional `short` label. Missing plan files give empty mappings. A line beginning with `[Changed by hand · …]` or `[Weakness round · …]` in the notes tells the close to use the round instruction for the chapter lookup.

## Read Chess King progress

The Chess King scripts only read pages and task records in a browser where you have signed in to [Chess King](https://learn.chessking.com/learning/course/98/tasks). The full baseline fails if your account lacks access to any `themes`, `topics` or `mate` course in the table below, but `band`, `open` and `chapters` courses report errors individually.

1. Run `python3 close_day.py prepare --full`. Open the file it prints, inspect it, and run its contents in the browser console on the tasks page. Keep the tab visible until the promise resolves.
2. Save the returned JSON as `ck_full.json` in the scheduler folder. Run `python3 close_day.py snapshot ck_full.json` once to establish the baseline. A new full snapshot replaces the baseline for the courses read successfully.
3. For each close, run `python3 close_day.py prepare`, run the newly printed snippet in the same browser, and save its returned JSON as `ck_result.json`. The reader accepts an object or its JSON string representation. Use a fresh readout for the date of the close in the plan's time zone.

The two JavaScript files at the repository root contain no player history. `ck_snippet.js` reads a full baseline and `ck_misses_snippet.js` starts with an empty batch. The Python renderer writes personalized versions to `out/`. Always use the printed path for current progress or missed tasks. Keep those files and the resulting JSON private.

To fetch earlier missed tasks, run `python3 close_day.py prepare --misses --limit 25`. If it prints a path, run that snippet and save the result as `ck_misses_result.json`. Import with `python3 close_day.py misses ck_misses_result.json`. Repeat while tasks remain. An empty batch fetches nothing.

### Course table

[`courses.py`](courses.py) lists the site IDs, chapters and lessons the browser should read. The close uses the same rows to recognize rounds, count new tasks and credit solves. Course, chapter and lesson numbers follow Chess King.

| Practice | Course | Kind and use |
| --- | --- | --- |
| Attack | 24 · Elementary Chess Tactics 1 | `themes` reads selected chapters for thematic attack rounds. |
| Attack | 26 · Elementary Chess Tactics 2 | `band` counts new tasks by difficulty across all chapters. |
| Attack | 8 · Chess Tactics for Beginners | `chapters` counts new tasks and credits rounds by named chapter. |
| Attack | 99 · Beginner Tactics Themes 1 | `open` uses all topics without a difficulty band. |
| Defense | 98 · Art of Defense | `topics` supplies mixed defense and numbered ranges in Defending From Mate. |
| Defense | 162 · Level 3 - Club Player | `band` uses only Protecting your pieces. |
| Mate defense | 163 · Level 4 - Intermediate | `mate` uses both parts of Defending against mate in 1. |
| Mate defense | 104 · Defense and counter attack | `mate` uses the five volumes of Avoiding checkmate. |
| Mate defense | 9 · Advanced Defense (Chess Puzzles) | `mate` uses the four volumes of Avoiding checkmate. |
| Mate defense | 42 · Earlier lessons | `mate` still counts lessons 85 through 91. |

For example, title a round `Chess King: Attack ECT 2 10 tasks (all topics 50~70)` and start its notes with `Elementary Chess Tactics 2 → Test → tick all chapters → New → Difficulty 50~70 → 10 tasks.` The opening instruction identifies a band or open round even after a partial solve changes the title. A chapter round such as `Chess King: Chess Tactics for Beginners, Draw, 3 tasks` identifies both course and chapter in its title. Solves in these separate courses stay out of generic rounds.

The attack order is 26, 8, 99 with `course_8_after_ect_2` enabled and 26, 99 otherwise. The defense order is 98, 162. The switch lets `prepare` ask for course 8 until its counts are available. An existing round can still request the course with the switch off. The switch adds no reminders by itself. The first complete read of a separate course establishes its baseline. A failed read holds that course's rounds for another try while the others can close.

### Mate defense credit

The mate sequence is 163, 104, 9. The close combines the listed lessons in all four mate courses, including 42, for one daily target of ten. It merges attempts already logged for the training day with new solves, counting each course and task ID once. The item gets a lesson breakdown and a score. These solves never fill ordinary rounds. An unfinished mate item does not carry forward like a round.

Establish the baseline before starting. If mate lessons are missing from the snapshot, the close absorbs their previous solves and reports the new baseline. When a new baseline omits mate lessons with no solved tasks, only the first successful readout at close triggers the warning `ck-mate: not seeded, absorbed N` (often `N = 0`). If the readout fails, it leaves the item open. The close checks open board and mate items from the last 14 days again. If later solves could complete an older mate item but their dates are unclear, it leaves the item open for you to tick or delete.

### Add a course

Add a row to `COURSES` under the numeric site ID. Copy the shape of a row of the same kind. Keep one `themes` row, one `topics` row and at least one `mate` row. For a separate course, give it a unique lowercase `key`, a side, a name, the chapter captions and lesson IDs, and the task total. Use `root` for a wrapper above the chapters and `skip` for excluded subtrees. To read only the listed chapters of a band or open course, set `only=True` and `strict=False`. A mate row lists its lesson IDs in `parts` with a caption and count for each.

Give a course a unique `turn` on its side to include it in the sequence. Start attack and defense with an unconditional band or topics course. For an optional later attack or defense course, set `switch` to a new `course_` key and enable it in the plan. The `always` flag includes a separate course in every readout. The `warn` flag adds a health warning for a failed read. Run both test files and prepare a fresh baseline before assigning rounds.

Some fields describe courses for a planner that is not included here. Only the planner uses the difficulty and supply settings `range`, `default`, `floor`, `cap`, `climb`, `min_new` and `low_pool`. It also uses `draws`, `tasks`, `rounds`, the descriptions and tips in `themes`, `topics`, `content` and `capture`, and the task totals in `levels` and `parts`. The close reads the lesson IDs from those pairs. For mate courses the name, chapter, filter and turn describe how to assign the work.

## Catch up on rapid games

Run the optional `catchup` step before `apply` to fill missing Games notes for unclosed training days. It needs the `chess-events` binary from chess-event-log, an insights checkout with `ingest.py`, and the board project used by `uv`. Set the paths above for the scheduled job. The scheduler polls the `chesscom.games` topic as the `claude-session` consumer.

~~~sh
python3 close_day.py catchup --dry-run
python3 close_day.py catchup
~~~

The preview polls the event log and reads Reminders. It prints the games it would send to ingest. The live run checks game URLs on their own lines in Games notes and compares completed items with `data/ingest.json`. It can upgrade a short automatic result to a full note. It processes distinct games oldest first and stops starting new jobs after five minutes.

Each job writes one event to `catchup_pending.jsonl` in the scheduler folder and runs `ingest.py` with that file and `--close` from the insights checkout. The file is overwritten for the next job. The command leaves the closed date unchanged. Run `apply` afterward even if a game was skipped or failed so the archive check can fill remaining slots.

## Close a day

Run the close after the day boundary. To automate it, schedule the command on the Mac and arrange a fresh browser readout first. No background job is installed by this repository.

~~~sh
python3 close_day.py apply --dry-run
python3 close_day.py apply
~~~

A preview can read Reminders, contact the public game archive and run the board tools. Use the fixture tests below for offline verification. `--ck PATH` selects another browser result. `--today YYYY-MM-DD` is available only with `apply --dry-run`.

- The first close starts with the earliest past game slot. Later runs use the last successfully closed date. Games count by end time, including games played after midnight before the boundary. They fill slots in template order.
- `check_puzzles` checks board answers and attaches result notes. Chess King rounds use newly solved tasks and tracked defense ranges. Missing or stale readouts leave Chess King items in place. A preview without a baseline treats reported solves as new, subject to the first-read rules for mate defense and separate courses.
- Unfinished study moves to future slots or a carry queue. Early work opens slots for later material. An unfinished weekly check moves to the next day. The close rereads reminders to avoid overwriting concurrent edits.
- The close backs up daily items it removes and study items it moves, then fills the horizon. Read failures can leave related items open. Check the health line in `run.log`, the warning reminder and any weekly check notes for follow-up.

### Check progress between closes

~~~sh
python3 close_day.py ck-now --dry-run
python3 close_day.py board-now --dry-run
~~~

Leave off `--dry-run` to apply the changes. Neither command closes the day or fills the horizon.

- `ck-now` uses a fresh Chess King readout for the current calendar date in the plan's time zone. It checks rounds and mate defense for the current training day, records attempts and misses, and adjusts upcoming rounds for work done ahead. Use `--ck PATH` for another result file.
- `board-now` checks items you ticked by hand during this training day. It covers the combined board drill item due today and book items, including books due later. It needs a completion time and skips open, paused or already scored items. It writes the result in place and leaves dates and queues alone.

Board, book and mate results for items ticked by hand include “Checked after your tick.” Ordinary Chess King rounds show how many tasks the site confirmed.

Both commands refuse to run from 15 minutes before `day_start_hour` until 45 minutes after it on the Mac's clock. In the example that is 02:45 up to, but excluding, 03:45. They check again after waiting for the lock. The restriction also applies to previews.

Use `python3 close_day.py ck-weekly` for scores by week and theme. `python3 close_day.py study-log --dry-run` previews a study log update and accepts repeated `--day` and `--kind` filters.

### Shared ingest lock and health

Keep the insights data folder writable even if you skip `catchup`. The scheduler creates it if needed. Use the same insights root for every writer so they share `data/ingest.lock`. The close and both daytime commands wait up to 12 minutes. Previews bypass the lock. `catchup` lets the ingest process acquire its own lock.

Check `run.log` and the day's `batch_health.json`, which keeps reports by source. The close records problems in a warning reminder. Pool and defense planning problems go to the next open weekly check if there is one. Some messages come from optional planning or ingest tools outside this repository.

| Log line or prefix | What to check |
| --- | --- |
| `WRITER: waited Ns for ingest lock` | The writer acquired the lock and continued. |
| `close_day apply: ingest lock held > 12 min (waited 720s), continuing` | Check Games notes for overlapping writes. The wait shown is the actual number of seconds. |
| `ck-now: ingest lock held > 12 min (waited 720s), skipped` | The next close picks up skipped runs since the last check for `ck-now`, `board-now`, `apply_plan` and `plan_week`. |
| `ck: skipped (reason), Chess King` | Sign in again for a sign-in or signed-out message. For a timeout or hidden tab, keep the Chess King tab visible. Rebuild a missing `ck_snapshot.json` with `prepare --full` and `snapshot`. Retry with a fresh readout. |
| `ck-mate: not read` | Check the mate lessons and retry the readout. |
| `ck-mate: not seeded, absorbed N` | Check the closing day's mate item by hand. |
| `ck-mate: DATE TITLE -> left open (N/10 solved, M later)` | Decide which day the solves belong to and settle the old item by hand. |
| `ck-attack: not read (reason)` | The next close retries course 26. Only courses with `warn=True` raise this warning. |
| `games: DATE has N rapid game(s) with no item` | Add the missing game items and record their results. |
| `games: skipped` | The archive check will retry at the next close. |
| `catchup: DATE URL: noted` | A full note was recorded. For `skipped:` or `failed:`, check the note and the reason. |
| `ingest: claude-session offset 42 game 900000000042 upsert_games exit 7 paused` | Fix the failed step and run `ingest.py --resume 42` in the insights checkout using the reported offset. |
| `puzzles: MODE unavailable (reason)` | Check the board answers or tick completed items by hand. The message `not on the board yet` raises no warning. |
| `topup: no plan file in PATH` | Check the optional weekly plan files. |
| `apply_plan: placements did not settle after N passes` | Review the affected rounds by hand. |
| `ck-pool: no New-task counts in the readout` or `ck-pool: no attack counts in the readout` | Repeat the readout to refresh the mixed or attack counts. |
| `attack pool: re-band did not settle` or `mixed pool: re-band did not settle` | Review the held rounds at the weekly check. |
| `attack pool:` or `mixed pool:` | Review the affected attack rounds or the remaining mixed defense tasks. |
| `defense: Defending From Mate is used up after Level 4` | Review the switch to mixed defense. The level name and last level come from the course table. |
| `shift: course order:` | Put the chapters back in order by hand. |
| `close_day apply error:` | Check the error in the log before retrying. |
| `health: ok` or `health: N problem(s)` | Check any warning or weekly check item mentioned. A late run means a close with work to do started outside the first two hours of the day. Keep the Mac awake at the boundary. |

## Backups and recovery

`deleted/YYYY-MM-DD.tsv` and `deleted/YYYY-MM-DD.moved.tsv` contain the due date, title, escaped notes, list and original ID. Inspect the relevant file and preview it before restoring.

~~~sh
python3 restore_items.py deleted/2026-01-05.tsv
python3 restore_items.py deleted/2026-01-05.tsv --apply
~~~

Restore accepts four fields without an ID or five with one. It validates the entire file and collapses duplicate IDs within it. Applying creates new reminders. Repeating a restore can create duplicates. It does not roll back queue positions or undo the moves already made.

Keep `plan.json`, `slots.json`, `state.json`, `study_log.json`, `batch_health.json`, `catchup_pending.jsonl`, `ck_*.json`, `out/`, `deleted/` and logs private. The state files retain queue positions, carry, closed dates and slot order. Keep them between runs.

## Reminders CLI

The CLI reads `plan.json` beside the executable. `dates`, `show` and `update` accept list names or `--plan PATH`. The plan must contain `lists` and `protected_lists`. Protected titles are excluded from listing and rejected as targets, including targets supplied by TSV rows.

| Command | Operation |
| --- | --- |
| lists | Print unprotected list titles. |
| dates, show | Print due dates or TSV rows containing ID, date, completion flag, title, notes, creation time, list and completion time. |
| add LIST FILE | Read TSV date, title, notes and optional target list. Print the new ID, date, title and list for each row. |
| update LIST... | Accept a JSON array on stdin. Match by ID or by title and optional date. A deletion requires an ID. Each match must be unique before any change is saved. |
| create-list NAME --like LIST | Create a list in the same account. |
| rename-list LIST NAME | Rename a uniquely matched list. |

## Offline tests

Install pytest in your Python environment. Node runs the fake Chess King page tests. The test suite stubs Reminders, the board, archive access, the event log and ingest. It needs no insights checkout or chess engine.

~~~sh
PYTHONDONTWRITEBYTECODE=1 STOCKFISH_PATH=/nonexistent/stockfish python3 -m pytest -q -p no:cacheprovider test_close_day.py test_courses.py
swiftc -typecheck reminders.swift
~~~

Released under the [MIT license](LICENSE).
