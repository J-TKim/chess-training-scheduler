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
| paused_slots | Four retired board slots in the example | Recognize older reminders during the close without adding them to new days. |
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

Add the first object to each template where you want one board reminder. Add the second to the weekday and Sunday templates for separate Mate defense practice on Monday, Wednesday, Friday and Sunday. Its alias recognizes items created under the earlier name.

~~~json
[
  {"name": "Chess Coach Board drills", "body": "@board_drills", "category": "puzzles"},
  {"name": "Mate defense ×10", "aliases": ["Simple Defense mate ×10"], "body": "@ck_mate_defense", "category": "puzzles", "weekdays": [0, 2, 4, 6]}
]
~~~

Do all six parts before Chess King. The close writes one result with a line for each part. Threats, Tactic or not?, Safety, Endgames and Line vision each have a target of ten cards or the number served if fewer. From your games counts the day's reviews and new cards.

For an automatic tick, reach `partial_min_share` in each nonempty part. A queue with zero cards counts as nothing due. Six empty queues alone earn no tick. If a readout fails, the reminder stays in place. For an unfinished drill removed at close, check the daily backup for progress.

Keep the four earlier slot definitions in `paused_slots` so the close can still recognize them, including the old Forcing scan title. Mate defense uses Chess King solves and gets its own result. For a Sunday planning reminder, use `{"name":"Weekly check","body":"@weekly_check","category":"general"}`.

## Paths and integrations

The close and the offline tests both work without the optional insights checkout, which is a separate private project.

The following environment variables are optional. Paths accept a leading tilde. Set overrides in the job's environment as well as your shell.

| Variable | Default when unset | Purpose |
| --- | --- | --- |
| CHESS_SCHEDULER_DIR | Folder containing the Python scripts | Location of the CLI, local plan, generated snippets, state, log and backups. |
| CHESSCOM_USERNAME | chess_com_user in the plan | Override the player without changing the file. |
| CHESS_INSIGHTS_DIR | chess-insights beside the scheduler folder | Insights checkout where `catchup` runs `ingest.py`. |
| CHESS_INSIGHTS_HOME | CHESS_INSIGHTS_DIR | Data root for `data/ingest.json`, `data/ingest.lock` and weekly plans in `data/plans/`. |
| CHESS_EVENTS_BIN | chess-events on PATH | Executable from chess-event-log used by `catchup`. |
| ANALYSIS_PROJECT | chess-coach-board beside the scheduler folder | Board checkout passed to uv run --project. |
| UV | uv on PATH | Executable name or path, useful in a scheduled job. |
| CHESS_DATA_DIR | ~/Library/Application Support/Chess Coach Board/data | Board data root. The scheduler can replace puzzles/external.jsonl here with cards from Chess King misses. |

The board checkout supplies `python -m server.insights attempts --mode` for `threats`, `scan`, `safety`, `deck`, `endgame` and `lines`, and `python -m server.insights explain --batch` for move explanations. The board readout uses local attempts and daily queue sizes. If the puzzles folder is absent, card export is skipped. Use a dedicated external card file because export replaces the whole file.

In optional weekly plans, `rounds` and `topups` map each `marker` to a `chapter`. The `chapters` object maps chapter numbers to `title` and `instruction` templates and an optional `short` label. Missing plan files give empty mappings.

## Read Chess King progress

The scripts run in a browser signed in to [Chess King](https://learn.chessking.com/learning/course/98/tasks). They read course pages and task records in that session. Course 24 supplies chapter-based attack drills, 26 supplies all-topics attack, 98 supplies defense, and selected lessons in 42, 104 and 9 supply mate defense. Course, chapter and lesson numbers follow the site.

1. Run `python3 close_day.py prepare --full`. Open the file it prints, inspect it, and run its contents in the browser console on the tasks page. Keep the tab visible until the promise resolves.
2. Save the returned JSON as `ck_full.json` in the scheduler folder. Run `python3 close_day.py snapshot ck_full.json` once to establish the baseline. A new full snapshot replaces the baseline for the courses read successfully.
3. For each close, run `python3 close_day.py prepare`, run the newly printed snippet in the same browser, and save its returned JSON as `ck_result.json`. The reader accepts an object or its JSON string representation. Use a fresh readout for the date of the close in the plan's time zone.

The two JavaScript files at the repository root contain no player history. `ck_snippet.js` reads a full baseline and `ck_misses_snippet.js` starts with an empty batch. The Python renderer writes personalized versions to `out/`. Always use the printed path for current progress or missed tasks. Keep those files and the resulting JSON private.

To fetch earlier missed tasks, run `python3 close_day.py prepare --misses --limit 25`. If it prints a path, run that snippet and save the result as `ck_misses_result.json`. Import with `python3 close_day.py misses ck_misses_result.json`. Repeat while tasks remain. This can also refresh the board deck.

### All-topics attack

For an Elementary Chess Tactics 2 round, use an attack title such as `Chess King: Attack ECT 2 10 tasks (all topics 50~70)` and start the notes with `Elementary Chess Tactics 2 → Test → tick all chapters → New → Difficulty 50~70 → 10 tasks.` The opening instruction identifies the round even after a partial solve changes the title. Only course 26 solves count toward it. These solves stay separate from course 24 and generic rounds.

Establish the baseline before starting the round. If an older snapshot lacks course 26, the first complete read of its 64 lessons records prior solves as the baseline. A failed read leaves those rounds in place for another try while the other courses can still close.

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
- `check_puzzles` checks board answers and attaches result notes. Chess King rounds use newly solved tasks and tracked defense ranges. Missing or stale readouts leave Chess King items in place. A preview without a baseline treats reported solves as new, subject to the first-read rules for mate defense and course 26.
- Unfinished study moves to future slots or a carry queue. Early work opens slots for later material. An unfinished weekly check moves to the next day. The close rereads reminders to avoid overwriting concurrent edits.
- The close backs up daily items it removes and study items it moves, then fills the horizon. Read failures can leave related items open. Check the health line in `run.log`, the warning reminder and any weekly check notes for follow-up.

Use `ck-now --dry-run` to preview only Chess King progress between closes. `ck-now` refuses to run from 02:45 until 03:45 on the Mac's clock. `ck-weekly` prints results by week and theme. `ck-deck --dry-run` previews the card export. `study-log --dry-run` accepts repeated `--day` and `--kind` filters. Each is a subcommand of `python3 close_day.py`.

### Shared ingest lock and health

Keep the insights data folder writable even if you skip `catchup`. The close creates it if needed. Use the same insights root for every writer so they share `data/ingest.lock`. Both `apply` and `ck-now` wait up to 12 minutes before reading Reminders. Dry runs bypass the lock. `catchup` lets the ingest process acquire its own lock.

Check `run.log` for the following lines. The day's `batch_health.json` keeps reports by source, including `catchup` and the close.

| Log line or prefix | What to check |
| --- | --- |
| `close_day apply: ingest lock held > 12 min (waited 720s), continuing` | The close went ahead. Check Games notes for overlapping writes. |
| `ck-now: ingest lock held > 12 min (waited 720s), skipped` | The next close reports the skip. It also picks up skips from `apply_plan`, `plan_week` and `save_stats`. Wait times are measured in seconds. |
| `catchup: DATE URL: noted` | A full note was recorded. For `skipped:` or `failed:`, check that game's note and the reported reason. |
| `ingest: claude-session offset 42 game 900000000042 upsert_games exit 7 paused` | Fix the failed step and run `ingest.py --resume 42` in the insights checkout, using the offset in the warning. |
| `ck-attack: not read (reason)` | The next close retries course 26. An absorbed baseline is informational. |
| `Stats snapshot: fetch failed (reason), using 2026-12-01.json (14 days old)` | A failed refresh warns when the saved snapshot is at least 14 days old. A newer fallback is recorded without a warning. |
| `Stats snapshot: fetch failed (reason), no snapshot found` | A failed refresh with no saved snapshot warns immediately. |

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
PYTHONDONTWRITEBYTECODE=1 STOCKFISH_PATH=/nonexistent/stockfish python3 -m pytest -q -p no:cacheprovider test_close_day.py
swiftc -typecheck reminders.swift
~~~

Released under the [MIT license](LICENSE).
