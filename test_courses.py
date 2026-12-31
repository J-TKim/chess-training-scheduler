import json
from pathlib import Path
import unittest
from unittest.mock import patch

import close_day as cd
import courses
from fixtures.courses import COURSES

HERE = Path(__file__).resolve().parent
live_courses = patch.object(courses, "COURSES", courses.COURSES)
courses.COURSES = COURSES


def snippet_pages(snippet):
    pages = json.loads(snippet.split("const PAGES = ", 1)[1].splitlines()[0].removesuffix(";"))
    return {page["course"]: page for page in pages}


@live_courses
class CourseTableTest(unittest.TestCase):
    def test_next_defense_course(self):
        first, second = courses.turns("defense", {})[:2]
        self.assertEqual((first["course"], first["climb"]), (98, True))
        self.assertEqual((second["course"], second["only"], second["strict"]), (162, True, False))
        self.assertEqual(second["chapters"], {1: ("Protecting your pieces", (2, 3, 4, 5))})
        self.assertEqual((second["tasks"], second["default"], second["floor"]), (274, (40, 50), 30))

    def test_shape(self):
        config = cd.settings(cd.load_json(HERE / "plan.example.json", None))
        common = {"side", "name"}
        band = {"range", "default", "floor"}
        separate = common | {"key", "chapters", "tasks"}
        required = {
            "themes": common | {"chapters", "themes"},
            "topics": common | band | {"family", "levels", "level_name", "topics", "cap", "min_new", "low_pool", "content", "capture"},
            "mate": common | {"turn", "chapter", "parts", "filter"},
            "band": separate | band | {"short"},
            "open": separate | {"short"},
            "chapters": separate | {"draws"},
        }
        optional = {"root", "skip"}
        for kind in ("themes", "topics"):
            matches = [n for n, row in courses.COURSES.items() if row["kind"] == kind]
            self.assertEqual(len(matches), 1, f"A second {kind} course has never been tried. Found {matches}")
        for course, row in courses.COURSES.items():
            with self.subTest(course=course):
                self.assertIs(type(course), int)
                for field, value in row.items():
                    self.assertIsNot(value, Ellipsis, f"course {course} needs a value for {field}")
                kind = row["kind"]
                self.assertIn(kind, required)
                if kind == "mate":
                    if "lessons" in row:
                        self.assertEqual(set(row), {"kind", "lessons"})
                    else:
                        self.assertEqual(set(row), required[kind] | {"kind"})
                        self.assertEqual(row["side"], "mate")
                        self.assertIs(type(row["turn"]), int)
                        self.assertTrue(row["filter"])
                    continue
                allowed = required[kind] | optional | {"kind"}
                if kind != "themes":
                    allowed |= {"turn", "switch"}
                if kind in ("band", "open", "chapters"):
                    allowed |= {"strict", "always", "warn", "field", "tag", "family", "rounds", "filter"}
                    self.assertRegex(row["key"], "^[a-z]+$")
                    if "filter" in row:
                        self.assertIsInstance(row["filter"], str)
                        self.assertTrue(row["filter"].strip())
                if kind in ("band", "open"):
                    allowed.add("only")
                    if row.get("only"):
                        self.assertIs(row["strict"], False)
                        self.assertTrue(row["chapters"])
                if kind in ("topics", "band"):
                    allowed.add("climb")
                for flag in ("only", "climb"):
                    if flag in row:
                        self.assertIs(type(row[flag]), bool)
                self.assertLessEqual(required[kind], row.keys())
                self.assertLessEqual(row.keys(), allowed)
                if "side" in row:
                    self.assertIn(row["side"], ("attack", "defense"))
                if "switch" in row:
                    self.assertTrue(row["switch"].startswith("course_"))
                if "short" in row:
                    for marker in config["forms"]["ck_range"]:
                        self.assertFalse(row["short"].startswith(marker.split()[-1]), row["short"])
                if "draws" in row:
                    self.assertLessEqual(set(row["draws"]), row["chapters"].keys())
                if "themes" in row:
                    self.assertLessEqual(row["themes"].keys(), set(row["chapters"]))
                    for theme in row["themes"].values():
                        self.assertEqual(set(theme), {"number", "name", "short", "range", "default"})
                for topic in row.get("topics", {}).values():
                    self.assertEqual(set(topic), {"name", "tip"})

    def test_unique_names_and_turns(self):
        rows = courses.courses().values()
        for key in ("key", "name", "short", "field", "tag", "family", "rounds", "scan", "seeded", "attempted",
                    "counts", "chapter", "switch"):
            values = [r[key] for r in rows if key in r and not (key == "chapter" and r["kind"] == "mate")]
            self.assertEqual(len(set(values)), len(values), (key, values))
        turns = [(r["side"], r["turn"]) for r in rows if "turn" in r]
        self.assertEqual(len(set(turns)), len(turns), turns)
        switches = {r["switch"]: True for r in rows if "switch" in r}
        for side in ("attack", "defense"):
            order = courses.turns(side, switches)
            if not order:
                self.fail(f"Give a band or topics course without a switch the first turn in {side}.")
            first = order[0]
            if first["kind"] not in ("band", "topics"):
                self.fail(f"Course {first['course']} ({first['kind']}) is first in {side}, which must start with a band or topics course.")
            if "switch" in first:
                self.fail(f"Remove the switch from course {first['course']} because it comes first in {side}.")
            for row in order[1:]:
                if row["kind"] == "topics":
                    self.fail(f"Put course {row['course']} (topics) first in {side}, ahead of course {first['course']}.")
        pools = ["attack", "defense", "any"] + [r["pool"] for r in rows if r["kind"] == "chapters"]
        self.assertEqual(len(set(pools)), len(pools), pools)


class CourseFixturesTest(unittest.TestCase):
    def test_page_order_and_names(self):
        rows = courses.courses()
        self.assertEqual(list(rows)[:8], [24, 98, 42, 104, 9, 26, 99, 8])
        self.assertEqual([r["course"] for r in courses.separate()][:3], [26, 99, 8])
        expected = {
            26: ("ect", "allAttack", "ck-attack", "attack_all", "rounds", "attack", False, True, True),
            99: ("btt", "btt", "ck-btt", "attack_btt1", "btt_rounds", "attack", True, True, False),
            8: ("ctb", "ctb", "ck-ctb", "attack_ctb", "ctb_rounds", "ctb", True, False, False),
        }
        self.assertEqual(rows[26]["scan"], "allAttackPool")
        self.assertEqual((rows[99]["seeded"], rows[99]["attempted"]), ("btt_seeded", "btt_attempted"))
        self.assertEqual((rows[8]["counts"], rows[8]["chapter"]), ("ctb_pool", "ctb_chapter"))
        keys = ("key", "field", "tag", "family", "rounds", "pool", "strict", "always", "warn")
        for course, names in expected.items():
            with self.subTest(course=course):
                self.assertEqual({k: rows[course][k] for k in keys}, dict(zip(keys, names)))
        self.assertEqual(courses.only("themes")["pool"], "attack")
        self.assertEqual(courses.only("topics")["pool"], "defense")
        self.assertIsNone(rows[42]["pool"])
        self.assertEqual([row["course"] for row in courses.turns("mate", {})], [104, 9])
        self.assertIsNone(rows[104]["pool"])
        rows[104]["parts"].clear()
        self.assertEqual(courses.courses()[104]["lessons"], (3, 4, 5, 6, 7))
        self.assertEqual(courses.only("topics")["floor"], 30)
        self.assertEqual(courses.only("topics")["family"], "mixed")

    def test_core_scan_names(self):
        self.assertEqual(courses.only("themes")["scan"], "attackPool")
        self.assertEqual(courses.only("topics")["scan"], "pool")
        with patch.dict(courses.COURSES[24], side="defense"):
            self.assertEqual(courses.only("themes")["scan"], "defensePool")
        self.assertEqual(courses.only("themes")["scan"], "attackPool")

    def test_turns_and_injected_row(self):
        self.assertEqual([r["course"] for r in courses.turns("attack", {})][:2], [26, 99])
        self.assertEqual([r["course"] for r in courses.turns("attack", {"course_8_after_ect_2": True})][:3], [26, 8, 99])
        row = dict(kind="open", side="defense", key="shield", name="Quiet Shield", short="QS",
                   switch="course_shield", turn=2, chapters={1: ("Cover", (2, 3)), 4: ("Flight", (4,))}, tasks=9)
        with patch.dict(courses.COURSES, {701: row}):
            added = courses.courses()[701]
            self.assertEqual(courses.separate()[-1], added)
            self.assertEqual(added["lessons"], (2, 3, 4))
            self.assertEqual((added["strict"], added["always"], added["warn"]), (True, False, False))
            self.assertEqual((added["family"], added["tag"], added["seeded"]), ("defense_shield", "ck-shield", "shield_seeded"))
            self.assertNotIn(added, courses.turns("defense", {"course_shield": False}))
            self.assertEqual(courses.turns("defense", {"course_shield": True})[:2], [courses.only("topics"), added])
            added["chapters"].clear()
            added["name"] = "Changed"
            self.assertEqual(courses.courses()[701]["name"], "Quiet Shield")
            self.assertEqual(courses.courses()[701]["lessons"], (2, 3, 4))
            del row["turn"]
            self.assertNotIn(courses.courses()[701], courses.turns("defense", {"course_shield": True}))
        self.assertNotIn(701, courses.courses())
        with patch.dict(courses.COURSES, {701: dict(courses.COURSES[98])}):
            del courses.COURSES[98]
            self.assertEqual(courses.only("topics")["course"], 701)

    def test_returned_topics_and_themes_are_independent(self):
        courses.only("topics")["topics"][41].clear()
        self.assertEqual(courses.only("topics")["topics"][41]["name"], "Interception")
        courses.only("themes")["themes"][69].clear()
        self.assertEqual(courses.only("themes")["themes"][69]["number"], 3)


class CourseRoundsTest(unittest.TestCase):
    def setUp(self):
        from test_close_day import PLAN

        self.plan = PLAN
        self.config = cd.settings(self.plan)

    def test_settings_passes_all_course_switches(self):
        plan = dict(self.plan, course_shield=True, course_fort=False, courses_other=True)
        config = cd.settings(plan)
        self.assertEqual({k: v for k, v in config.items() if k.startswith("course_")},
                         {k: v for k, v in plan.items() if k.startswith("course_")})
        self.assertNotIn("courses_other", config)

    def test_marker_owners(self):
        for title, course in (("Chess King: Mixed defense 10 tasks", 98), ("Chess King: Mixed 10 problems", 98),
                              ("Chess King: Attack 10 tasks", 24), ("Chess King: Offense 10 problems", 24),
                              ("Chess King: Defense Level 2 #10~19", None), ("Chess King 10 tasks ①", None),
                              ("Hand title", None)):
            with self.subTest(title=title):
                self.assertEqual(cd.round_course(dict(title=title), self.config), course)

    def test_chapter_titles_do_not_need_notes(self):
        title = "Chess King: Chess Tactics for Beginners, Draw, 3 tasks"
        self.assertEqual(cd.round_course(dict(title=title, notes=None), self.config), 8)
        self.assertEqual(cd.title_chapter(title, self.config), (8, 14))
        self.assertEqual(cd.title_chapter("Chess King: Attack 3 tasks", self.config), (None, None))
        title = "Chess King: Elementary Chess Tactics 2, Decoy to a knight fork, 3 tasks"
        self.assertEqual(cd.title_chapter(title, self.config), (None, None))

    @live_courses
    def test_course_round_with_and_without_a_filter(self):
        self.assertEqual(cd.course_round((40, 50), self.config, course=162), (
            "Chess King: Mixed defense Protecting pieces 10 tasks (40~50)",
            "Level 3 - Club Player: 600 to 1000 ELO → Test → tick only the chapter Protecting your pieces "
            "→ New → Difficulty 40~50 → 10 tasks. Before blocking, check: does this move also stop the other threats? "
            "When solved, tick this item. If the app hides the course, set its filter to ELO 600 to 1000, category Basic training.",
        ))
        self.assertEqual(cd.course_round((50, 70), self.config, course=26), (
            "Chess King: Attack ECT 2 10 tasks (all topics 50~70)",
            "Elementary Chess Tactics 2 → Test → tick all chapters → New → Difficulty 50~70 → 10 tasks. "
            "Before moving: list every check, capture and threat; for a capture, count the attackers again. "
            "When solved, tick this item.",
        ))

    def test_one_new_course_at_a_time(self):
        from test_close_day import item

        defense = f"Before blocking, check: does this move also stop the other threats? {cd.FINISH}"
        attack = ("Before moving: list every check, capture and threat; for a capture, count the attackers again. "
                  f"{cd.FINISH}")
        band = dict(kind="band", range=(10, 110), default=(30, 40), floor=30)
        cases = [
            (701, dict(band, side="defense", key="shield", name="Quiet Shield", short="QS", turn=2),
             "Chess King: Mixed defense QS 2 tasks (all topics 30~40)",
             "Quiet Shield → Test → tick all chapters → New → Difficulty 30~40 → 2 tasks. " + defense,
             "defense", None, (30, 40)),
            (702, dict(kind="open", side="defense", key="fort", name="Build a Fort", short="BF", turn=2),
             "Chess King: Mixed defense BF (diagnostic) 2 tasks (all topics)",
             "Build a Fort → Test → tick all chapters → New → 2 tasks. " + defense,
             "defense", None, None),
            (703, dict(kind="chapters", side="defense", key="guard", name="Guard Duty", draws=(2, 9), turn=2,
                       filter="category Defense"),
             "Chess King: Guard Duty, Cover, 2 tasks",
             "Guard Duty → Test → tick only the chapter Cover → New → 2 tasks. " + defense
             + " If the app hides the course, set its filter to category Defense.",
             "guard", 2, None),
            (704, dict(band, side="attack", key="spear", name="Sharp Spear", short="SS", turn=0),
             "Chess King: Attack SS 2 tasks (all topics 30~40)",
             "Sharp Spear → Test → tick all chapters → New → Difficulty 30~40 → 2 tasks. " + attack,
             "attack", None, (30, 40)),
            (705, dict(band, side="defense", key="shield", name="Quiet Shield", short="QS", turn=2, only=True, strict=False,
                       filter="ELO 500 to 900"),
             "Chess King: Mixed defense QS 2 tasks (30~40)",
             "Quiet Shield → Test → tick only the chapters Cover and Flight → New → Difficulty 30~40 → 2 tasks. " + defense
             + " If the app hides the course, set its filter to ELO 500 to 900.",
             "defense", None, (30, 40)),
            (706, dict(kind="open", side="defense", key="fort", name="Build a Fort", short="BF", turn=2, only=True, strict=False,
                       filter="category Practice"),
             "Chess King: Mixed defense BF (diagnostic) 2 tasks",
             "Build a Fort → Test → tick only the chapters Cover and Flight → New → 2 tasks. " + defense
             + " If the app hides the course, set its filter to category Practice.",
             "defense", None, None),
        ]
        for course, fields, title, instruction, pool, chapter, span in cases:
            row = dict(fields, chapters={2: ("Cover", (3,)), 9: ("Flight", (10,))}, tasks=12)
            with self.subTest(course=course), patch.dict(courses.COURSES, {course: row}):
                self.assertEqual(cd.course_round(span, self.config, 2, course=course, diagnostic=True, chapter=chapter),
                                 (title, instruction))
                if course == 704:
                    self.assertEqual(cd.course_round(span, self.config, 2), (title, instruction))
                if course == 702:
                    self.assertEqual(cd.course_round(None, self.config, 2, course=course),
                                     (title.replace(" (diagnostic)", ""), instruction))
                marker = "[Why this round · week of 12/1 · 1/12]"
                rnd = item("new", title, notes="  " + instruction + "\n\n" + marker + "\nDifficulty 80~90")
                self.assertEqual(cd.count_pool(title, self.config), pool)
                self.assertEqual(cd.round_course(rnd, self.config), course)
                self.assertEqual(cd.round_chapter(rnd, {marker: 69}, {}, self.config), chapter)
                self.assertEqual(cd.round_band(rnd["notes"], self.config), span)
                self.assertEqual(cd.round_size(title, self.config), 2)
                self.assertIsNone(cd.round_course(dict(title="Chess King 2 tasks", notes=instruction), self.config))
                if chapter:
                    self.assertEqual(cd.title_chapter(title, self.config), (course, chapter))
                    other = dict(title=title, notes=courses.COURSES[99]["name"] + cd.ALL_CHAPTERS)
                    self.assertEqual(cd.round_course(other, self.config), course)
                    self.assertIsNone(cd.count_pool(title.replace("Cover", "Bogus"), self.config))
                else:
                    owner, other = (24, 98) if pool == "attack" else (98, 24)
                    self.assertEqual(cd.round_course(dict(title=title, notes=marker + "\n" + instruction), self.config), owner)
                    wrong = "Chess King: Attack" if pool == "defense" else "Chess King: Mixed defense"
                    self.assertEqual(cd.round_course(dict(title=wrong, notes=instruction), self.config), other)
                    marker_title = "Chess King: Offense 2 problems" if pool == "attack" else "Chess King: Mixed 2 problems"
                    self.assertEqual(cd.round_course(dict(title=marker_title, notes=instruction), self.config), course)
                if row["kind"] == "open":
                    self.assertIsNone(cd.round_band(instruction + "\nDifficulty 80~90", self.config))
                solve = dict(course=course, lesson=3, chapter=2, id=7, progress=1)
                self.assertTrue(cd.in_pool(pool, solve, chapter, course=course))
                self.assertFalse(cd.in_pool("any", solve))
                for old, old_pool in ((24, "attack"), (98, "defense"), (26, "attack"), (99, "attack"), (8, "ctb")):
                    self.assertFalse(cd.in_pool(old_pool, solve, course=old))
                    self.assertFalse(cd.in_pool(pool, dict(solve, course=old), chapter, course=course))
                others = [dict(solve, course=c) for c in (98, 26, 8, 99)]
                if chapter:
                    others.append(dict(solve, id=8, lesson=10, chapter=9))
                available = others + [solve]
                credits = {}
                with patch.object(cd, "describe_verdict"):
                    cd.settle_items([rnd], cd.count_pool_order(), {}, {}, set(), available, {}, None, self.config, {}, {}, credits)
                self.assertEqual(available, others)
                self.assertEqual(credits, {f"{course}/7": (rnd, span)})
                self.assertTrue(rnd["title"].endswith("1 tasks (left)"))
                self.assertEqual(rnd["notes"].splitlines()[0].strip(), instruction)
                self.assertEqual(cd.round_course(rnd, self.config), course)

    def test_pool_order_follows_page_order_even_for_unscheduled_courses(self):
        row = dict(kind="chapters", chapters={2: ("Cover", (3,))}, tasks=5, draws=(2,))
        with patch.dict(courses.COURSES, {
            701: dict(row, side="defense", name="Guard Duty", key="guard"),
            702: dict(row, side="attack", name="Sharp Spear", key="spear"),
            703: dict(row, side="defense", name="Build a Fort", key="fort"),
        }):
            order = ("attack", "ctb", "spear", "defense", "guard", "fort")
            self.assertEqual(cd.count_pool_order(), order + ("any",))
            self.assertEqual(cd.count_pool_order(upcoming=True), order)
        self.assertEqual(cd.count_pool_order(), ("attack", "ctb", "defense", "any"))
        self.assertEqual(cd.count_pool_order(upcoming=True), ("attack", "ctb", "defense"))
