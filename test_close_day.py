import argparse
import ast
import contextlib
import datetime
import importlib.util
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
import zoneinfo
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import add_days
import close_day as cd
import restore_items

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ATTEMPTS = os.path.join(FIXTURES, "attempts")
ATTEMPTS_STUB = os.path.join(FIXTURES, "attempts_stub.py")


EXAMPLE_PLAN = Path(__file__).with_name("plan.example.json")


def setUpModule():
    # Block real services even if a scenario forgets to provide a fake.
    stack = contextlib.ExitStack()
    unittest.addModuleCleanup(stack.close)
    stack.enter_context(mock.patch.dict(os.environ, CHESSCOM_USERNAME=""))
    stack.enter_context(mock.patch.object(cd, "PLANS_DIR", os.path.join(FIXTURES, "no-plans")))
    stack.enter_context(mock.patch.object(cd, "EXTERNAL_CARDS_PATH", os.path.join(FIXTURES, "no-board", "external.jsonl")))
    stack.enter_context(mock.patch.object(cd.urllib.request, "urlopen", side_effect=AssertionError("unexpected network call")))
    for module in (cd, add_days):
        stack.enter_context(mock.patch.object(module, "run_reminders", side_effect=AssertionError("unexpected Reminders call")))
    stack.enter_context(mock.patch.object(cd, "EXPLAIN_COMMAND", (sys.executable, "-I", STUB, "ok")))
    stack.enter_context(mock.patch.object(cd, "ATTEMPTS_COMMAND", (sys.executable, "-I", ATTEMPTS_STUB, "ok", "--mode")))


DAY = datetime.date(2026, 12, 1)
TODAY = datetime.date(2026, 12, 2)
SLOTS = [
    {"name": "Rapid game 1", "aliases": ["Rapid game one (old name)"], "body": "@game", "category": "games"},
    {"name": "Threat quiz x10", "aliases": ["Threat quiz (old name)"], "body": "@threat_quiz", "category": "puzzles"},
    {"name": "Mistake review", "body": "@mistake_deck", "category": "puzzles"},
    {"name": "Safety check x10", "body": "@safety_check", "category": "puzzles"},
    {"name": "Forcing scan ×10", "body": "@forcing_scan", "category": "puzzles"},
    {"name": "Chess King 10 tasks ①", "body": "@ck", "category": "chess_king"},
    {"name": "Chess King 10 tasks ②", "body": "@ck", "category": "chess_king"},
]
LISTS = {
    "general": "Chess training",
    "chess_king": "Chess King",
    "videos": "Videos",
    "study": "Study",
    "games": "Games",
    "puzzles": "Puzzles",
}
# The second marker form is read when parsing and never written.
MARKERS = {
    "warning": ["⚠️ Overnight close problem", "⚠️ Old warning"],
    "problem": "Problem",
    "principles": ["Learned", "Takeaways"],
    "game_note_header": "[Result · {day} done]",
    "result": ["Result", "Outcome"],
    "progress": ["Progress", "Partial"],
    "ahead": ["Solved ahead", "Early"],
    "carried": ["(moved from {day})", "(carried from {day})"],
    "override": ["Changed by hand", "Manual change"],
    "paused": ["Paused", "On hold"],
    "why": ["Why this round · week of {day} · {index}/{total}", "Reason · {day} · {index}/{total}"],
    "topup_why": ["Why this round · week of {day} · top-up {n}", "Reason · {day} · top-up {n}"],
    "video": ["Video:", "Clip:"],
    "lesson": ["Lesson:", "Class:"],
    "course": ["Course:"],
    "book": ["Tactics book"],
    "chess_king": ["Chess King"],
    "ck_attack": ["Chess King: Attack", "Chess King: Offense"],
    "ck_mixed": ["Chess King: Mixed defense", "Chess King: Mixed"],
    "ck_range": ["Chess King: Defense Level", "Chess King: Defence Level"],
    "ck_tasks": ["{n} tasks", "{n} problems"],
    "ck_left": ["{n} tasks (left)", "{n} problems (to go)"],
    "average_score": ["average score", "mean score"],
    "chapter": ["Chapter", "Ch."],
    "difficulty": ["Difficulty"],
}
PLAN = {
    "lists": LISTS,
    "horizon_days": 7,
    "timezone": "Asia/Seoul",
    "day_start_hour": 3,
    "chess_com_user": "example_player",
    "clock_checkpoints": [[10, 14], [20, 10], [30, 6], [40, 3]],
    "clock_time_control": "900+10",
    "markers": MARKERS,
    "texts": {"game": "g", "threat_quiz": "q", "mistake_deck": "d", "safety_check": "s", "forcing_scan": "f", "ck_mate_defense": "Solve ten", "ck": "c"},
    "templates": {"weekday": SLOTS, "saturday": SLOTS, "sunday": SLOTS},
    "queues": {},
    "fallback": {},
}
BOARD_PLAN = dict(
    PLAN,
    partial_min_share=1.0,
    texts=dict(PLAN["texts"], board_drills="Solve all six.\nWhy: practise each part."),
    templates={name: [
        SLOTS[0],
        {"name": "Chess Coach Board drills", "body": "@board_drills", "category": "puzzles"},
        *SLOTS[5:],
        {"name": "Mate defense ×10", "body": "@ck_mate_defense", "category": "puzzles", "weekdays": [0, 2, 4, 6]},
    ] for name in PLAN["templates"]},
    paused_slots=[
        dict(SLOTS[1], name="Threat quiz ×10"),
        dict(SLOTS[4], name="Tactic or not? ×10", aliases=["Forcing scan ×10"]),
        dict(SLOTS[3], name="Safety check ×10"),
        SLOTS[2],
    ],
)
with mock.patch.dict(os.environ, CHESSCOM_USERNAME=""):
    CONFIG = cd.settings(PLAN)
ZONE = CONFIG["timezone"]

THREATS_DONE = (
    "[Result · 12/1 done · auto-checked]\n"
    "11 answered · right first try 8/11 (threat 4/6 · no threat 3/3 · free piece 1/2) · "
    "missed threats: Knight c2 fork (Nxc2+) · Rook d1 mate (Rd1#)"
)
DECK_DONE = (
    "[Result · 12/1 done · auto-checked]\n"
    "13 answered of 13 (3 due + 10 new) · right first try 9/13 · median 8 s/card · "
    "missed cards: Nd2 (played Kh2 in 6.5s) · Nd6 (played Kh6 in 10.5s) · Nd1 (played Kh1 in 13.5s) +1 more"
)


def item(item_id, title, day=DAY, completed=False, notes="link", slot=cd.NO_SLOT):
    return {"id": item_id, "date": day.isoformat(), "day": day, "completed": completed, "title": title,
            "notes": notes, "created": "2026-11-30T12:00:00.000Z", "list": LISTS["general"], "slot": slot}


class FakeBoard:
    # Threats and deck use the saved board answers. Tests can serve other answers or omit a mode.
    def __init__(self, fixtures=True):
        self.answers = {mode: {"mode": mode, "docs": {}, "records": {}} for mode in ("scan", "safety")}
        self.answers["deck"] = {"mode": "deck", "docs": {}, "records": {}, "queue": {}}
        for mode in ("threats", "deck") if fixtures else ():
            with open(os.path.join(ATTEMPTS, f"{mode}.json"), encoding="utf-8") as f:
                self.answers[mode] = json.load(f)
        self.failures = {}
        self.calls = []

    def load(self, mode):
        self.calls.append(mode)
        if mode in self.failures:
            raise self.failures[mode]
        if mode not in self.answers:
            raise ValueError(cd.NOT_ON_BOARD)
        return self.answers[mode]

    def doc(self, mode, card_id):
        return self.answers[mode]["docs"][card_id]

    def put(self, mode, records, docs, queue=None):
        self.answers[mode] = {"mode": mode, "docs": docs, "records": {record["id"]: record for record in records}}
        if queue is not None:
            self.answers[mode]["queue"] = queue


class BoardTestCase(unittest.TestCase):
    def setUp(self):
        self.board = FakeBoard()
        patcher = mock.patch.object(cd, "load_attempts", self.board.load)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_check(self, items, state=None, plan=PLAN):
        ops = {}
        state = state or {"closed_through": "2026-11-30"}
        with contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_puzzles(plan, state, items, ops, TODAY, CONFIG)
        return ops, report


class PuzzleCloseTest(BoardTestCase):
    def test_settle_puzzle_appends_a_ticked_result_after_progress(self):
        notes = "link\n\n[Progress · 12/1] 6/10 solved"
        puzzle = item("p", "Threat quiz x10", completed=True, notes=notes)
        ops = {}
        verdict = cd.settle_puzzle(puzzle, ops, DAY, "below_threshold", [], CONFIG)
        self.assertEqual(verdict, "ticked")
        self.assertEqual(ops["p"]["body"], notes + "\n\n[Result · 12/1 auto-checked] (ticked by hand)\nnothing found in the records")

    def test_a_paused_item_is_neither_settled_nor_counted(self):
        # A paused item is closed by the pause itself; the overnight check must not add a "ticked by hand" result.
        paused = item("t", "Threat quiz x10", completed=True, notes="link\n\n[Paused · 12/1] moving to the Chess Coach Board")
        legacy = item("t2", "Threat quiz x10", completed=True, notes="link\n\n[On hold · 12/1] older marker form")
        ops, report = self.run_check([paused, legacy, item("d", "Mistake review")])
        self.assertEqual(set(ops), {"d"})
        self.assertEqual(ops["d"], {"id": "d", "body": "link\n\n" + DECK_DONE, "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])
        self.assertEqual(self.board.calls, ["deck"])

    def test_tactic_or_not_with_no_answers_is_untouched_or_ticked_by_hand(self):
        # No answers that day: the item is untouched while open and gets a "ticked by hand" result once ticked.
        # The old name is an alias, so a pre-rename item still settles.
        tactic = {"name": "Tactic or not? ×10", "aliases": ["Forcing scan ×10"], "body": "@forcing_scan", "category": "puzzles"}
        template = [tactic if slot["body"] == "@forcing_scan" else slot for slot in SLOTS]
        plan = dict(PLAN, templates={"weekday": template, "saturday": template, "sunday": template})
        ops, report = self.run_check([item("u", "Tactic or not? ×10")], plan=plan)
        self.assertEqual((ops, report), ({}, ["puzzles: 2026-12-01..2026-12-01 checked (1 untouched)"]))
        ticked = "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\nnothing found in the records"
        ops, report = self.run_check([item("k", "Tactic or not? ×10", completed=True)], plan=plan)
        self.assertEqual(ops, {"k": {"id": "k", "body": ticked, "completed": True}})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 ticked)"])
        ops, report = self.run_check([item("f", "Forcing scan ×10", completed=True)], plan=plan)
        self.assertEqual(ops, {"f": {"id": "f", "body": ticked, "completed": True}})

    def test_items_of_a_slot_moved_to_paused_slots_are_still_settled_by_name(self):
        # The night after the pause, the day being closed still has its quiz item from before the pause.
        threat = next(slot for slot in SLOTS if slot["body"] == "@threat_quiz")
        template = [slot for slot in SLOTS if slot is not threat]
        plan = dict(PLAN, templates={"weekday": template, "saturday": template, "sunday": template}, paused_slots=[threat])
        ops, _ = self.run_check([item("t", "Threat quiz (old name)"), item("d", "Mistake review")], plan=plan)
        self.assertEqual(ops["t"], {"id": "t", "body": "link\n\n" + THREATS_DONE, "completed": True})
        self.assertEqual(ops["d"], {"id": "d", "body": "link\n\n" + DECK_DONE, "completed": True})

    def unanswer(self, mode, card_id):
        self.board.doc(mode, card_id).update(history=[])

    def test_full_day_ticks_both_items_with_result_blocks(self):
        # 11 answers fall on the 12/1 training day, which runs from 03:00 KST: one at 03:10 KST counts, one at 03:30 KST
        # on 12/2 does not, and one re-answer of an older position counts with its 12/1 try.
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review")])
        self.assertEqual(ops["t"], {"id": "t", "body": "link\n\n" + THREATS_DONE, "completed": True})
        self.assertEqual(ops["d"], {"id": "d", "body": "link\n\n" + DECK_DONE, "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 done)"])

    def test_item_with_a_legacy_name_is_still_found(self):
        ops, _ = self.run_check([item("t", "Threat quiz (old name)")])
        self.assertEqual(ops["t"]["body"], "link\n\n" + THREATS_DONE)

    def test_short_day_completes_items_with_partial_results(self):
        for ply in (23, 27, 29, 33, 35):
            self.unanswer("threats", f"thr-900000000001-{ply}")
        # One review that was due on 12/1 is left untouched.
        self.board.doc("deck", "mis-900000000001-12")["history"].pop()
        ops, _ = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review")])
        self.assertEqual(
            ops["t"]["body"],
            "link\n\n[Result · 12/1 partial · auto-checked]\n6 answered · right first try 3/6 (threat 1/3 · no threat 2/2 · free piece 0/1) · "
            "missed threats: Knight c2 fork (Nxc2+) · Rook d1 mate (Rd1#)",
        )
        self.assertTrue(ops["t"]["completed"])
        self.assertIn("12 answered of 13 (3 due + 10 new)", ops["d"]["body"])
        self.assertTrue(ops["d"]["body"].startswith("link\n\n[Result · 12/1 partial · auto-checked]"))
        self.assertTrue(ops["d"]["completed"])

    def test_chess_king_cards_are_labelled_without_a_played_move(self):
        # Chess King deck cards (made-up ids) have no played move; their label names the source instead.
        cards = [
            {"id": "external:ck-98-970302", "best_san": "Rd8#", "label": "Chess King"},
            {"id": "external:ck-98-970303", "best_san": "Qxh7+"},
            {"id": "mis-900000000009-11", "best_san": "Qd1", "played_san": "Qd8", "secs": 4},
        ]
        docs = {card["id"]: {"history": [{"at": "2026-12-01T09:00:00.000Z", "ok": False}]} for card in cards}
        self.board.put("deck", cards, docs, {"2026-12-01": {"due": 0, "new": 3}})
        ops, _ = self.run_check([item("d", "Mistake review")])
        self.assertIn("right first try 0/3 (games 0/1 · Chess King 0/2)", ops["d"]["body"])
        self.assertIn("missed cards: Rd8# (Chess King) · Qxh7+ (external:ck-98-970303) · Qd1 (played Qd8 in 4s)", ops["d"]["body"])

    def test_untouched_day_writes_nothing(self):
        # Nothing in the fixtures was answered on 11/27.
        ops, report = self.run_check([item("t", "Threat quiz x10", day=DAY - datetime.timedelta(days=4))],
                                     {"closed_through": "2026-11-26"})
        self.assertEqual(ops, {})
        self.assertIn("untouched", report[0])

    def test_hand_ticked_item_gets_marked_result(self):
        for ply in (23, 27, 29, 33, 35):
            self.unanswer("threats", f"thr-900000000001-{ply}")
        ops, _ = self.run_check([item("t", "Threat quiz x10", completed=True)])
        self.assertTrue(ops["t"]["body"].startswith("link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n6 answered"))

    def test_item_with_a_block_already_is_left_alone(self):
        ops, report = self.run_check([item("t", "Threat quiz x10", notes="link\n\n[Result · 12/1 partial · auto-checked]\n3 answered")])
        self.assertEqual(ops, {})
        self.assertIn("1 already", report[0])

    def test_block_in_a_legacy_form_also_counts(self):
        ops, report = self.run_check([item("t", "Threat quiz x10", notes="link\n\n[Outcome · 12/1 partial · auto-checked]\n3 answered")])
        self.assertEqual(ops, {})
        self.assertIn("1 already", report[0])

    def test_a_quiz_the_board_lacks_has_no_answers_but_still_records_a_hand_tick(self):
        # Until its board mode ships, a quiz reads as answered nowhere: open items stay untouched and a hand-ticked
        # one gets the "ticked by hand" result, as with the frozen dump before.
        for mode in ("threats", "deck"):
            del self.board.answers[mode]
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review", completed=True)])
        self.assertEqual(ops, {"d": {"id": "d", "body": "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\nnothing found in the records", "completed": True}})
        self.assertEqual(
            report,
            ["puzzles: threats unavailable (not on the board yet)", "puzzles: deck unavailable (not on the board yet)",
             "puzzles: 2026-12-01..2026-12-01 checked (1 ticked, 1 untouched)"],
        )

    def test_a_failing_call_leaves_that_quiz_untouched_and_the_others_are_checked(self):
        self.board.failures["threats"] = ValueError("RuntimeError: made-up failure")
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review", completed=True)])
        self.assertEqual(set(ops), {"d"})
        self.assertEqual(report[0], "puzzles: threats unavailable (RuntimeError: made-up failure)")

    def test_an_unreadable_answer_leaves_that_quiz_untouched(self):
        # Every day of the quiz is read before anything is written, so a bad answer writes nothing for it.
        self.board.doc("threats", "thr-900000000001-15")["history"] = "not a list"
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review")])
        self.assertEqual(set(ops), {"d"})
        self.assertEqual(report[0], "puzzles: threats unavailable ('str' object has no attribute 'get')")

    def test_a_bad_answer_on_a_later_day_writes_nothing_for_the_earlier_day_either(self):
        # Closing 11/30 and 12/1 together: 11/30 reads fine, 12/1 hits an unreadable time, so neither is written.
        docs = {"thr-900000000006-31": {"history": [{"at": "2026-11-30T01:00:00.000Z", "ok": True, "expected": "threat"}, {"at": "not a time"}]}}
        self.board.put("threats", [{"id": "thr-900000000006-31", "expected": "threat"}], docs)
        earlier = item("t0", "Threat quiz x10", day=DAY - datetime.timedelta(days=1))
        ops, report = self.run_check([earlier, item("t", "Threat quiz x10")], {"closed_through": "2026-11-29"})
        self.assertEqual(ops, {})
        self.assertTrue(report[0].startswith("puzzles: threats unavailable (Invalid isoformat string"), report[0])

    def test_a_quiz_with_no_answers_leaves_its_item_untouched(self):
        self.board.answers["threats"]["docs"] = {}
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("d", "Mistake review")])
        self.assertNotIn("t", ops)
        self.assertTrue(ops["d"]["completed"])
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done, 1 untouched)"])

    def test_a_quiz_with_no_items_is_not_asked_for(self):
        self.run_check([item("d", "Mistake review")])
        self.assertEqual(self.board.calls, ["deck"])


class ThreatCloseTest(BoardTestCase):
    FOUR = "right first try 2/4 (threat 0/1 · no threat 1/1 · free piece 1/2) · missed threats: Knight c2 fork (Nxc2+)"

    def serve(self, plies, queue=None):
        answer = self.board.answers["threats"]
        ids = [f"thr-900000000001-{ply}" for ply in plies]
        self.board.put("threats", [answer["records"][i] for i in ids], {i: answer["docs"][i] for i in ids}, queue)

    def check(self, completed=False):
        ops, report = self.run_check([item("t", "Threat quiz x10", completed=completed)])
        return ops.get("t"), report

    def test_ten_answers_finish_the_item_with_the_board_line(self):
        self.serve(range(15, 35, 2))
        op, report = self.check()
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 done · auto-checked]\n"
                              "10 answered · right first try 7/10 (threat 3/5 · no threat 3/3 · free piece 1/2) · "
                              "missed threats: Knight c2 fork (Nxc2+) · Rook d1 mate (Rd1#)"})
        self.assertIn("1 done", report[0])

    def test_four_answers_get_the_verdict_for_the_number_served(self):
        for served, header, verdict in ((4, "[Result · 12/1 done · auto-checked]", "done"), (6, "[Result · 12/1 partial · auto-checked]", "partial")):
            with self.subTest(served=served):
                self.serve((15, 17, 25, 33), queue={DAY.isoformat(): served})
                op, report = self.check()
                expected = {"id": "t", "completed": True, "body": f"link\n\n{header}\n4 answered of {served} served · " + self.FOUR}
                self.assertEqual(op, expected)
                self.assertIn(f"1 {verdict}", report[0])

    def test_a_full_or_missing_queue_keeps_the_ten_card_goal(self):
        for queue in ({DAY.isoformat(): 10}, {"2026-11-30": 4}, {}, None):
            with self.subTest(queue=queue):
                self.serve((15, 17, 25, 33), queue=queue)
                op, report = self.check()
                self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered · " + self.FOUR})
                self.assertIn("1 partial", report[0])

    def test_no_answers_are_untouched_even_when_zero_cards_were_served(self):
        self.serve([], queue={DAY.isoformat(): 0})
        op, _ = self.check()
        self.assertIsNone(op)
        self.serve([], queue={DAY.isoformat(): 4})
        op, report = self.check()
        self.assertIsNone(op)
        self.assertIn("1 untouched", report[0])

    def test_one_am_counts_toward_the_previous_training_day(self):
        self.serve((17,), queue={DAY.isoformat(): 1})
        self.board.doc("threats", "thr-900000000001-17")["history"][0]["at"] = "2026-12-02T01:00:00+09:00"
        op, _ = self.check()
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 done · auto-checked]\n"
                              "1 answered of 1 served · right first try 1/1 (no threat 1/1)"})

    def test_only_the_first_answer_across_a_card_and_its_copy_counts(self):
        self.serve((15, 35))
        card_id, copy_id = "thr-900000000001-15", "thr-900000000001-35"
        records = self.board.answers["threats"]["records"]
        records[copy_id] = dict(records[card_id], id=copy_id, alias_of=card_id)
        first = self.board.doc("threats", card_id)["history"][0]
        at = "2026-12-01T09:30:00.000Z"
        self.board.doc("threats", copy_id)["history"] = [
            dict(first, id=f"{copy_id}@{at}", at=at),
            dict(first, id=f"{copy_id}@{first['at']}", answer="c2", ok=True),
        ]
        first.update(answer="c2", ok=True)
        op, _ = self.check()
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · right first try 0/1 (threat 0/1) · "
                              "missed threats: Knight c2 fork (Nxc2+)"})

    def test_a_short_day_ticked_by_hand_keeps_the_score(self):
        self.serve((15, 17, 25, 33), queue={DAY.isoformat(): 6})
        op, report = self.check(completed=True)
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n"
                              "4 answered of 6 served · " + self.FOUR})
        self.assertIn("1 ticked", report[0])

    def test_free_piece_answers_count_in_the_score_and_never_as_missed_threats(self):
        self.serve((25, 33))
        op, _ = self.check()
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n2 answered · right first try 1/2 (free piece 1/2)"})

    def test_misses_use_the_card_id_without_pv_and_list_at_most_three(self):
        self.serve((15, 19, 23, 27))
        del self.board.answers["threats"]["records"]["thr-900000000001-15"]["pv"]
        for ply in (23, 27):
            self.board.doc("threats", f"thr-900000000001-{ply}")["history"][0]["ok"] = False
        op, _ = self.check()
        self.assertEqual(op, {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered · right first try 0/4 (threat 0/4) · "
                              "missed threats: thr-900000000001-15 · Rook d1 mate (Rd1#) · Bishop e4 takes (Bxe4) +1 more"})

    def test_threats_and_safety_each_use_their_own_queue(self):
        self.serve((15, 17, 25, 33), queue={DAY.isoformat(): 4})
        attempt = safety_attempt("2026-12-01T10:00:00.000Z", "safe", "safe")
        self.board.put("safety", [{"id": "saf-s1"}], {"saf-s1": {"history": [attempt]}}, {DAY.isoformat(): 6})
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("s", "Safety check x10")])
        self.assertEqual(ops["t"], {"id": "t", "completed": True, "body": "link\n\n[Result · 12/1 done · auto-checked]\n"
                                    "4 answered of 4 served · " + self.FOUR})
        self.assertIn("[Result · 12/1 partial · auto-checked]\n1 answered of 6 served", ops["s"]["body"])
        self.assertTrue(ops["s"]["completed"])
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done, 1 partial)"])


SAFETY_LABEL = {"hung_piece": "hung a piece", "allowed_mate": "allowed mate"}


def safety_attempt(at, expected, answer, ok=None, secs=10.0, move_san="Nd5", kind="hung_piece"):
    # One history entry as server/core/puzzle_safety.py _attempt files it: answer is "safe" or the square of the piece
    # tapped as lost; an unsafe card is right only with the piece that is really lost (ok says which).
    ok = answer == "safe" if expected == "safe" else bool(ok)
    return {"at": at, "ok": ok, "expected": expected, "answer": answer, "kind": kind if expected == "unsafe" else None,
            "move_san": move_san, "secs": secs}


class SafetyCloseTest(BoardTestCase):
    # Safety answers as the board's `attempts --mode safety` prints them (B1, main 7980d43), counted on close_day's
    # training day (03:00 to 03:00 Seoul) with each card's first attempt that day. All ids are made up.
    LINE = ("10 answered · right first try 6/10 (unsafe 3/6, flagged 4/6 · safe 3/4) · false alarms 1 · median 10 s/card"
            " · missed unsafe: f3 (allowed mate) · Bb5 (hung a piece) · Qh5 (hung a piece)")

    def day(self):
        at = lambda hour: f"2026-12-01T0{hour}:00:00.000Z"
        return {
            "saf-u1": safety_attempt(at(1), "unsafe", "d5", ok=True, secs=9),
            "saf-u2": safety_attempt(at(2), "unsafe", "c6", ok=True, secs=11),
            "saf-u3": safety_attempt(at(3), "unsafe", "safe", secs=7, move_san="f3", kind="allowed_mate"),
            "saf-u4": safety_attempt(at(4), "unsafe", "e4", ok=False, secs=20, move_san="Bb5"),
            "saf-u5": safety_attempt(at(5), "unsafe", "g7", ok=True, secs=13),
            "saf-u6": safety_attempt(at(6), "unsafe", "safe", secs=6, move_san="Qh5"),
            "saf-s1": safety_attempt(at(7), "safe", "a2", secs=15),
            "saf-s2": safety_attempt(at(8), "safe", "safe", secs=5),
            "saf-s3": safety_attempt(at(9), "safe", "safe", secs=8),
            "saf-s4": safety_attempt("2026-12-01T10:00:00.000Z", "safe", "safe", secs=12),
        }

    def serve(self, attempts, labels=True, queue=None):
        histories = {}
        for card_id, attempt in attempts:
            histories.setdefault(card_id, []).append(attempt)
        docs = {card_id: {"pid": card_id, "set": "safety", "history": history} for card_id, history in histories.items()}
        records = [
            {"id": card_id, "expected": history[-1]["expected"], "move_san": history[-1]["move_san"], "kind": history[-1]["kind"],
             "kind_label": SAFETY_LABEL.get(history[-1]["kind"]) if labels else None}
            for card_id, history in histories.items()
        ]
        self.board.put("safety", records, docs, queue)

    def four(self):
        return [(card_id, attempt) for card_id, attempt in self.day().items() if card_id in ("saf-u1", "saf-u3", "saf-s1", "saf-s2")]

    FOUR = ("right first try 2/4 (unsafe 1/2, flagged 1/2 · safe 1/2) · false alarms 1 · median 8 s/card · "
            "missed unsafe: f3 (allowed mate)")

    def check(self, safety):
        ops, report = self.run_check([safety])
        return ops.get(safety["id"]), report

    def test_ten_cards_finish_the_item_with_the_board_line(self):
        self.serve(self.day().items())
        op, report = self.check(item("s", "Safety check x10"))
        self.assertEqual(op, {"id": "s", "body": "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE, "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])

    def test_four_cards_complete_the_item_with_a_partial_result(self):
        self.serve(self.four())
        op, report = self.check(item("s", "Safety check x10"))
        self.assertEqual(op, {"id": "s", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered · " + self.FOUR})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 partial)"])

    def test_a_day_the_board_served_fewer_than_ten_is_done_once_each_is_answered(self):
        # A small pool: the board's queue says it served 4 cards on 12/1, so 4 answers finish the item.
        self.serve(self.four(), queue={"2026-12-01": 4})
        op, report = self.check(item("s", "Safety check x10"))
        self.assertEqual(op, {"id": "s", "body": "link\n\n[Result · 12/1 done · auto-checked]\n4 answered of 4 served · " + self.FOUR,
                              "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])

    def test_partial_result_includes_the_served_count(self):
        self.serve(self.four(), queue={"2026-12-01": 6})
        op, _ = self.check(item("s", "Safety check x10"))
        self.assertEqual(op, {"id": "s", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered of 6 served · " + self.FOUR})

    def test_a_full_queue_or_a_queue_without_the_day_keeps_the_ten_card_rule(self):
        for queue in ({"2026-12-01": 10}, {"2026-11-30": 4}, {}):
            with self.subTest(queue=queue):
                self.serve(self.four(), queue=queue)
                op, _ = self.check(item("s", "Safety check x10"))
                self.assertEqual(op, {"id": "s", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered · " + self.FOUR})

    def test_a_day_the_board_served_nothing_is_untouched(self):
        self.serve([], queue={"2026-12-01": 0})
        op, _ = self.check(item("s", "Safety check x10"))
        self.assertIsNone(op)

    def test_a_card_played_at_one_in_the_morning_counts_toward_the_previous_training_day(self):
        attempts = [(card_id, attempt) for card_id, attempt in self.day().items() if card_id != "saf-s4"]
        attempts.append(("saf-s4", safety_attempt("2026-12-01T16:00:00.000Z", "safe", "safe", secs=12)))
        self.serve(attempts)
        op, _ = self.check(item("s", "Safety check x10"))
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE)

    def test_only_the_first_attempt_of_each_card_that_day_counts(self):
        attempts = list(self.day().items()) + [("saf-u3", safety_attempt("2026-12-01T11:00:00.000Z", "unsafe", "f3", ok=True, secs=4, move_san="f3", kind="allowed_mate"))]
        self.serve(attempts)
        op, _ = self.check(item("s", "Safety check x10"))
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE)

    def test_a_record_without_a_kind_label_shows_the_move_alone(self):
        self.serve([(card_id, attempt) for card_id, attempt in self.day().items() if card_id == "saf-u3"], labels=False)
        op, _ = self.check(item("s", "Safety check x10"))
        self.assertTrue(op["body"].endswith("missed unsafe: f3"), op["body"])

    def test_hand_ticked_short_day_is_marked(self):
        self.serve(self.four())
        op, _ = self.check(item("s", "Safety check x10", completed=True))
        self.assertTrue(op["body"].startswith("link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n4 answered"), op["body"])

    def test_rerun_on_a_settled_item_changes_nothing(self):
        self.serve(self.day().items())
        first, _ = self.check(item("s", "Safety check x10"))
        op, report = self.check(item("s", "Safety check x10", completed=True, notes=first["body"]))
        self.assertIsNone(op)
        self.assertIn("1 already", report[0])

    def test_no_safety_answers_leave_the_item_untouched(self):
        op, report = self.check(item("s", "Safety check x10"))
        self.assertIsNone(op)
        self.assertIn("1 untouched", report[0])

    def test_threat_and_safety_items_are_settled_side_by_side(self):
        self.serve(self.day().items())
        ops, report = self.run_check([item("t", "Threat quiz x10"), item("s", "Safety check x10")])
        self.assertEqual(ops["t"]["body"], "link\n\n" + THREATS_DONE)
        self.assertEqual(ops["s"]["body"], "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE)
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 done)"])

    def test_safety_item_is_not_carried(self):
        self.assertIsNone(cd.stream_of(item("s", "Safety check x10"), CONFIG))


def deck_attempt(at, ok, played=None, secs=8.0):
    # One deck history entry as server/core/puzzle_mistakes.py record_practice_result files it.
    return {"at": at, "ok": ok, "played": played, "secs": secs}


class DeckCloseTest(BoardTestCase):
    # Mistake review on the board's `attempts --mode deck`: queue[<training day>] holds the day's {"due", "new"} as the
    # deck first served it; a card counts as answered with its first history entry that training day.
    def serve(self, attempts, queue):
        histories = {}
        for card_id, attempt in attempts:
            histories.setdefault(card_id, []).append(attempt)
        records = [{"id": card_id, "best": "d1h8", "best_san": f"Qh{card_id.split(':')[-1]}", "played": "g1h1", "played_san": "Kh1"}
                   for card_id in histories]
        self.board.put("deck", records, {card_id: {"history": history} for card_id, history in histories.items()}, queue)

    def answers(self, n, wrong=()):
        return [(f"key:white:{k}", deck_attempt(f"2026-12-01T{k:02d}:00:00.000Z", k not in wrong, secs=4 + k)) for k in range(1, n + 1)]

    def check(self, completed=False):
        ops, report = self.run_check([item("d", "Mistake review", completed=completed)])
        return ops.get("d"), report

    def test_a_partly_answered_deck_gets_a_partial_result(self):
        self.serve(self.answers(7, wrong=(2, 5)), {"2026-12-01": {"due": 4, "new": 6}})
        op, report = self.check()
        self.assertEqual(
            op,
            {"id": "d", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n7 answered of 10 (4 due + 6 new) · right first try 5/7 · median 8 s/card · "
             "missed cards: Qh2 (played Kh1) · Qh5 (played Kh1)"},
        )
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 partial)"])

    def test_a_cleared_queue_finishes_the_item(self):
        self.serve(self.answers(5, wrong=(3,)), {"2026-12-01": {"due": 2, "new": 3}})
        op, _ = self.check()
        self.assertEqual(
            op,
            {"id": "d", "body": "link\n\n[Result · 12/1 done · auto-checked]\n5 answered of 5 (2 due + 3 new) · right first try 4/5 · "
             "median 7 s/card · missed cards: Qh3 (played Kh1)", "completed": True},
        )

    def test_a_card_played_at_one_in_the_morning_counts_toward_the_previous_training_day(self):
        late = [("key:white:9", deck_attempt("2026-12-01T16:00:00.000Z", True, secs=9))]
        self.serve(self.answers(4) + late, {"2026-12-01": {"due": 1, "new": 4}, "2026-12-02": {"due": 0, "new": 10}})
        op, _ = self.check()
        self.assertTrue(op["body"].startswith("link\n\n[Result · 12/1 done · auto-checked]\n5 answered of 5 (1 due + 4 new)"), op["body"])

    def test_only_the_first_answer_of_a_card_that_day_counts(self):
        again = [("key:white:2", deck_attempt("2026-12-01T09:30:00.000Z", True, secs=3))]
        self.serve(self.answers(3, wrong=(2,)) + again, {"2026-12-01": {"due": 0, "new": 3}})
        op, _ = self.check()
        self.assertIn("3 answered of 3 (0 due + 3 new) · right first try 2/3", op["body"])

    def test_no_queue_and_no_answers_is_untouched(self):
        self.serve([], {})
        op, report = self.check()
        self.assertIsNone(op)
        self.assertIn("1 untouched", report[0])

    def test_an_empty_queue_with_no_answers_is_untouched(self):
        self.serve([], {"2026-12-01": {"due": 0, "new": 0}})
        op, _ = self.check()
        self.assertIsNone(op)

    def test_answers_without_a_queue_stay_partial_and_say_so(self):
        # Without a queue size the recorded attempts establish a partial result.
        self.serve(self.answers(12), {})
        op, _ = self.check()
        self.assertEqual(op, {"id": "d", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n12 answered (no queue for 12/1) · right first try 12/12 · median 10 s/card"})

    def test_a_hand_tick_on_a_partial_day_keeps_the_line(self):
        self.serve(self.answers(3), {"2026-12-01": {"due": 2, "new": 8}})
        op, _ = self.check(completed=True)
        self.assertTrue(op["body"].startswith("link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n3 answered of 10"), op["body"])

    def test_mixed_day_splits_the_first_answers_by_source(self):
        game = {"id": "mis-900000000009-11", "played_san": "Rd1", "best_san": "Rd8#"}
        ck = {"id": "external:ck-98-970303", "best_san": "Qxh7+", "label": "Chess King"}
        other = {"id": "external:other-1", "best_san": "Nd5"}
        first = deck_attempt("2026-12-01T09:00:00Z", False)
        right = deck_attempt("2026-12-01T09:01:00Z", True)
        docs = {game["id"]: {"history": [right]}, ck["id"]: {"history": [first, right]}, other["id"]: {"history": [right]}}
        self.board.put("deck", [game, ck, other], docs, {DAY.isoformat(): {"due": 1, "new": 2}})
        op, _ = self.check()
        self.assertEqual(
            op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n3 answered of 3 (1 due + 2 new) · "
            "right first try 2/3 (games 1/1 · Chess King 0/1) · median 8 s/card · missed cards: Qxh7+ (Chess King)",
        )

    def test_ck_only_day_keeps_the_original_score_line(self):
        ck = {"id": "external:ck-98-970303", "best_san": "Qxh7+"}
        game = {"id": "mis-900000000009-11", "played_san": "Rd1", "best_san": "Rd8#"}
        docs = {ck["id"]: {"history": [deck_attempt("2026-12-01T09:00:00Z", True)]},
                game["id"]: {"history": [deck_attempt("2026-11-30T09:00:00Z", True)]}}
        self.board.put("deck", [ck, game], docs, {DAY.isoformat(): {"due": 1, "new": 0}})
        op, _ = self.check()
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n1 answered of 1 (1 due + 0 new) · "
                         "right first try 1/1 · median 8 s/card")


class MergedCardTest(BoardTestCase):
    # A copy of a card (the same position and move from another game) carries alias_of in its record; its
    # answers count with the card it points at. All ids are made up.
    def test_deck_copies_answered_the_same_day_count_as_one_card_with_the_first_answer(self):
        records = [{"id": "mis-900000000005-9", "best_san": "d4", "played_san": "Nf3", "secs": 1},
                   {"id": "mis-900000000004-9", "best_san": "d4", "played_san": "Nf3", "secs": 1, "alias_of": "mis-900000000005-9"},
                   {"id": "mis-900000000003-9", "best_san": "d4", "played_san": "Nf3", "secs": 1, "alias_of": "mis-900000000005-9"}]
        # The first copy answered that day was missed; the two right answers after it were seen seconds before.
        docs = {"mis-900000000004-9": {"history": [{"at": "2026-12-01T09:00:00.000Z", "ok": False}]},
                "mis-900000000005-9": {"history": [{"at": "2026-12-01T09:00:01.000Z", "ok": True}]},
                "mis-900000000003-9": {"history": [{"at": "2026-12-01T09:00:02.000Z", "ok": True}]}}
        self.board.put("deck", records, docs, {"2026-12-01": {"due": 0, "new": 1}})
        ops, _ = self.run_check([item("d", "Mistake review")])
        self.assertEqual(
            ops["d"]["body"],
            "link\n\n[Result · 12/1 done · auto-checked]\n1 answered of 1 (0 due + 1 new) · right first try 0/1 · "
            "missed cards: d4 (played Nf3 in 1s)",
        )

    def test_threat_copies_count_once(self):
        records = [{"id": "thr-900000000006-31", "expected": "threat"},
                   {"id": "thr-900000000006-35", "expected": "threat", "alias_of": "thr-900000000006-31"}]
        answer = lambda at, ok: {"history": [{"at": at, "ok": ok, "expected": "threat"}]}
        docs = {"thr-900000000006-31": answer("2026-12-01T10:00:05.000Z", True), "thr-900000000006-35": answer("2026-12-01T10:00:00.000Z", True)}
        self.board.put("threats", records, docs)
        ops, _ = self.run_check([item("t", "Threat quiz x10")])
        self.assertTrue(ops["t"]["body"].startswith("link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · right first try 1/1"))


# The board's labels for the motifs these fixtures use; its attempts records carry them as motif_label.
MOTIF_LABEL = {"capture": "wins material", "fork": "fork", "mate": "mate", "pin": "pin"}


def scan_attempt(at, expected, call, moves=(), line_moves=None, secs=20.0, best_san="Qxc6", motif="capture"):
    # One history entry as server/core/puzzle_scan.py _attempt files it, with its ok rule: a tactic card is right
    # when called a tactic and the whole line was played right first time, a no-tactic card when called no tactic.
    moves = [dict(zip(("uci", "ok", "verdict"), step)) for step in moves]
    if expected == "tactic":
        ok = call == "tactic" and len(moves) == line_moves and all(step["ok"] for step in moves)
    else:
        ok = call == "no_tactic"
    return {"id": f"card@{at}", "at": at, "ok": ok, "expected": expected, "call": call, "moves": moves,
            "line_moves": line_moves if expected == "tactic" else None, "motif": motif, "best_san": best_san, "secs": secs}


class ScanCloseTest(BoardTestCase):
    # Tactic or not? answers as the board's `attempts --mode scan` prints them, counted on close_day's training day
    # (03:00 to 03:00 Seoul) with each card's first attempt that day. All ids are made up.
    TACTIC = {"name": "Tactic or not? x10", "aliases": ["Forcing scan ×10"], "body": "@forcing_scan", "category": "puzzles"}
    LINE = ("10 answered · right first try 6/10 (tactic 2/5, called 3/5 · no tactic 4/5) · false alarms 1 · median 17 s/card"
            " · missed tactic: Qxc6 (wins material) · Nf7+ (fork)")

    def setUp(self):
        super().setUp()
        template = [self.TACTIC if slot["body"] == "@forcing_scan" else slot for slot in SLOTS]
        self.plan = dict(PLAN, templates={"weekday": template, "saturday": template, "sunday": template})

    def day(self):
        # 12/1 in Seoul: 5 tactic and 5 no-tactic cards. t1 and t3 are hits played right first time (t3 ends early
        # in mate), t2 is a hit with a wrong second move, t4 and t5 are missed tactics, n1 is a false alarm.
        at = lambda hour: f"2026-12-01T0{hour}:00:00.000Z"
        return {
            "scn-t1": scan_attempt(at(1), "tactic", "tactic", [("b5c7", True, "line"), ("c7a8", True, "line")], 2, secs=12),
            "scn-t2": scan_attempt(at(2), "tactic", "tactic", [("b5c7", True, "line"), ("c7e8", False, "wrong")], 2, secs=30),
            "scn-t3": scan_attempt(at(3), "tactic", "tactic", [("a1a8", True, "mate")], 1, secs=18, best_san="Ra8#", motif="mate"),
            "scn-t4": scan_attempt(at(4), "tactic", "no_tactic", secs=25),
            "scn-t5": scan_attempt(at(5), "tactic", "no_tactic", secs=22, best_san="Nf7+", motif="fork"),
            "scn-n1": scan_attempt(at(6), "no_tactic", "tactic", [("e2e4", False, "false_alarm")], secs=40),
            "scn-n2": scan_attempt(at(7), "no_tactic", "no_tactic", secs=8),
            "scn-n3": scan_attempt(at(8), "no_tactic", "no_tactic", secs=10),
            "scn-n4": scan_attempt(at(9), "no_tactic", "no_tactic", secs=14),
            "scn-n5": scan_attempt("2026-12-01T10:00:00.000Z", "no_tactic", "no_tactic", secs=16),
        }

    def serve(self, attempts, queue=None):
        histories = {}
        for card_id, attempt in attempts:
            histories.setdefault(card_id, []).append(attempt)
        docs = {card_id: {"pid": card_id, "set": "scan", "history": history} for card_id, history in histories.items()}
        records = [
            {"id": card_id, "expected": history[-1]["expected"], "best_san": history[-1]["best_san"], "motif": history[-1]["motif"],
             "motif_label": MOTIF_LABEL.get(history[-1]["motif"])}
            for card_id, history in histories.items()
        ]
        self.board.put("scan", records, docs, queue)

    def check(self, tactic):
        ops, report = self.run_check([tactic], plan=self.plan)
        return ops.get(tactic["id"]), report

    def test_ten_cards_finish_the_item_with_the_coaching_line(self):
        self.serve(self.day().items())
        op, report = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(op, {"id": "f", "body": "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE, "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])

    def test_only_the_first_attempt_of_each_card_that_day_counts(self):
        attempts = list(self.day().items())
        # t2 played again right later that day, n2 again at 03:30 Seoul on 12/2 (the next training day), n3 first seen on 11/30.
        attempts.append(("scn-t2", scan_attempt("2026-12-01T11:00:00.000Z", "tactic", "tactic", [("b5c7", True, "line"), ("c7a8", True, "line")], 2, secs=5)))
        attempts.append(("scn-n2", scan_attempt("2026-12-01T18:30:00.000Z", "no_tactic", "tactic", secs=99)))
        attempts.insert(0, ("scn-n3", scan_attempt("2026-11-30T09:00:00.000Z", "no_tactic", "tactic", secs=99)))
        self.serve(attempts)
        op, _ = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE)

    def test_a_card_played_at_one_in_the_morning_counts_toward_the_previous_training_day(self):
        # The training day runs 03:00 to 03:00 Seoul (plan.json day_start_hour), as for games and Chess King: n5 played
        # at 01:00 on 12/2 completes the 12/1 item.
        attempts = [(card_id, attempt) for card_id, attempt in self.day().items() if card_id != "scn-n5"]
        attempts.append(("scn-n5", scan_attempt("2026-12-01T16:00:00.000Z", "no_tactic", "no_tactic", secs=16)))
        self.serve(attempts)
        op, report = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 done · auto-checked]\n" + self.LINE)
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])

    def test_a_short_day_completes_the_scan_with_a_partial_result(self):
        self.serve([(card_id, attempt) for card_id, attempt in self.day().items() if card_id in ("scn-t1", "scn-t4", "scn-n1", "scn-n2")])
        op, report = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(
            op,
            {"id": "f", "completed": True, "body": "link\n\n[Result · 12/1 partial · auto-checked]\n4 answered · right first try 2/4 (tactic 1/2, called 1/2 · no tactic 1/2) · "
             "false alarms 1 · median 18 s/card · missed tactic: Qxc6 (wins material)"},
        )
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 partial)"])

    THREE = "right first try 3/3 (tactic 1/1, called 1/1 · no tactic 2/2) · false alarms 0 · median 10 s/card"

    def three(self):
        return [(card_id, attempt) for card_id, attempt in self.day().items() if card_id in ("scn-t1", "scn-n2", "scn-n3")]

    def test_a_day_the_board_served_fewer_than_ten_is_done_once_each_is_answered(self):
        # A small mix: the board's queue says it served 3 cards on 12/1 and all 3 were answered.
        self.serve(self.three(), queue={"2026-12-01": 3})
        op, report = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(op, {"id": "f", "body": "link\n\n[Result · 12/1 done · auto-checked]\n3 answered of 3 served · " + self.THREE,
                              "completed": True})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 done)"])

    def test_without_the_boards_queue_a_short_day_falls_back_to_ten_cards(self):
        # Without a queue size, three scan answers count toward the ten-card goal.
        self.serve(self.three())
        op, report = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(op["body"], "link\n\n[Result · 12/1 partial · auto-checked]\n3 answered · " + self.THREE)
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (1 partial)"])

    def test_more_than_three_missed_tactics_are_cut_short(self):
        missed = [(f"scn-m{n}", scan_attempt(f"2026-12-01T0{n}:30:00.000Z", "tactic", "no_tactic", secs=n, best_san=f"Q{n}", motif="pin"))
                  for n in range(1, 6)]
        self.serve(missed)
        op, _ = self.check(item("f", "Tactic or not? x10"))
        self.assertTrue(op["body"].endswith("missed tactic: Q1 (pin) · Q2 (pin) · Q3 (pin) +2 more"))

    def test_a_record_without_a_motif_label_shows_the_move_alone_and_a_missing_time_is_left_out(self):
        self.serve([("scn-x1", dict(scan_attempt("2026-12-01T01:00:00.000Z", "tactic", "no_tactic", motif="new_kind"), secs=None))])
        op, _ = self.check(item("f", "Tactic or not? x10"))
        self.assertEqual(
            op["body"],
            "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · right first try 0/1 (tactic 0/1, called 0/1 · no tactic 0/0) · false alarms 0 · "
            "missed tactic: Qxc6",
        )

    def test_a_ticked_item_carries_the_line_and_the_old_name_still_settles(self):
        self.serve([(card_id, attempt) for card_id, attempt in self.day().items() if card_id in ("scn-t1", "scn-n2")])
        op, _ = self.check(item("f", "Forcing scan ×10", completed=True))
        self.assertTrue(op["body"].startswith("link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n2 answered · right first try 2/2"))
        self.assertTrue(op["completed"])


class DrillCloseTest(BoardTestCase):
    ENDGAME_ONE = "right first try 1/1 (draw 1/1) · median 37 s/card"
    LINES_ONE = "right first try 0/1 (best move 0/1) · median 4 s/card"
    ENDGAME_FOUR = "4 answered · right first try 3/4 (win 1/2 · draw 2/2) · median 38 s/card"
    LINES_FOUR = "4 answered · right first try 1/4 (hanging piece 1/2 · best move 0/2) · median 6 s/card"

    def setUp(self):
        super().setUp()
        template = SLOTS + [
            {"name": "Endgames ×10", "body": "@endgames", "category": "puzzles"},
            {"name": "Line vision ×10", "body": "@line_vision", "category": "puzzles"},
        ]
        self.plan = dict(PLAN, templates={"weekday": template, "saturday": template, "sunday": template})
        self.items = [item("e", "Endgames ×10"), item("l", "Line vision ×10")]

    def serve(self, count, queue=None):
        for mode in ("endgame", "lines"):
            records, docs = [], {}
            for n in range(1, count + 1):
                card_id = f"{mode}-t{n}"
                at = f"2026-12-01T12:{n:02d}:00"
                if mode == "endgame":
                    kind = expected = "draw" if n % 2 else "win"
                    moves = [{"uci": "e1e2", "san": "Ke2", "secs": 36 + n}]
                    attempt = {"at": at, "ok": n not in (2, 5, 8), "goal": kind, "moves": moves, "secs": 36 + n}
                else:
                    kind, expected = ("reply", "b1c3") if n % 2 else ("hanging", "d4")
                    ok = n not in (1, 3, 4)
                    answer = expected if ok else ("b1a3" if kind == "reply" else "e5")
                    attempt = {"at": at, "ok": ok, "kind": kind, "answer": answer, "expected": expected, "secs": 3.1 + n}
                records.append({"id": card_id, "kind": kind, "expected": expected})
                docs[card_id] = {"pid": card_id, "set": mode, "history": [attempt]}
            self.board.put(mode, records, docs, queue or {})

    def test_ten_answers_finish_both_items_with_ordered_splits(self):
        self.serve(10)
        ops, report = self.run_check(self.items, plan=self.plan)
        self.assertEqual(ops["e"], {"id": "e", "completed": True, "body": "link\n\n[Result · 12/1 done · auto-checked]\n"
                                    "10 answered · right first try 7/10 (win 3/5 · draw 4/5) · median 42 s/card"})
        self.assertEqual(ops["l"], {"id": "l", "completed": True, "body": "link\n\n[Result · 12/1 done · auto-checked]\n"
                                    "10 answered · right first try 7/10 (hanging piece 4/5 · best move 3/5) · median 9 s/card"})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 done)"])
        self.assertEqual(self.board.calls, ["endgame", "lines"])

    def test_four_answers_complete_both_items_with_partial_results(self):
        self.serve(4)
        ops, report = self.run_check(self.items, plan=self.plan)
        header = "link\n\n[Result · 12/1 partial · auto-checked]\n"
        self.assertEqual(ops["e"], {"id": "e", "completed": True, "body": header + self.ENDGAME_FOUR})
        self.assertEqual(ops["l"], {"id": "l", "completed": True, "body": header + self.LINES_FOUR})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 partial)"])

    def test_below_threshold_saves_progress_without_ticking_the_items(self):
        self.serve(4)
        ops, progress = {}, {}
        config = dict(CONFIG, partial_min_share=0.5)
        with contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_puzzles(self.plan, {"closed_through": "2026-11-30"}, self.items, ops, TODAY, config, puzzle_progress=progress)
        self.assertEqual(ops, {})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 untouched)"])
        self.assertEqual(progress, {"e": "[Progress · 12/1]\n" + self.ENDGAME_FOUR, "l": "[Progress · 12/1]\n" + self.LINES_FOUR})

    def test_only_the_first_try_on_the_training_day_counts(self):
        self.serve(2)
        for mode in ("endgame", "lines"):
            doc = self.board.doc(mode, f"{mode}-t1")
            first = doc["history"][0]
            first["at"] = "2026-12-02T01:00:00"
            doc["history"] = [dict(first, at="2026-12-01T02:59:59", ok=not first["ok"], secs=99), first,
                              dict(first, at="2026-12-02T02:59:59", ok=not first["ok"], secs=1)]
            self.board.doc(mode, f"{mode}-t2")["history"][0]["at"] = "2026-12-02T03:00:00"
        ops, _ = self.run_check(self.items, plan=self.plan)
        self.assertEqual(ops["e"]["body"], "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · " + self.ENDGAME_ONE)
        self.assertEqual(ops["l"]["body"], "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · " + self.LINES_ONE)

    def test_copies_count_once_toward_a_short_queue(self):
        self.serve(2, queue={DAY.isoformat(): 1})
        for mode in ("endgame", "lines"):
            self.board.answers[mode]["records"][f"{mode}-t2"]["alias_of"] = f"{mode}-t1"
        ops, report = self.run_check(self.items, plan=self.plan)
        self.assertEqual(ops["e"]["body"], "link\n\n[Result · 12/1 done · auto-checked]\n1 answered of 1 served · " + self.ENDGAME_ONE)
        self.assertEqual(ops["l"]["body"], "link\n\n[Result · 12/1 done · auto-checked]\n1 answered of 1 served · " + self.LINES_ONE)
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 done)"])

    def test_missing_side_and_time_leave_out_the_split_and_median(self):
        self.serve(1)
        for mode, key in (("endgame", "goal"), ("lines", "kind")):
            attempt = self.board.doc(mode, f"{mode}-t1")["history"][0]
            del attempt[key]
            attempt["secs"] = None
        ops, _ = self.run_check(self.items, plan=self.plan)
        self.assertEqual(ops["e"]["body"], "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · right first try 1/1")
        self.assertEqual(ops["l"]["body"], "link\n\n[Result · 12/1 partial · auto-checked]\n1 answered · right first try 0/1")

    def test_no_answers_leave_both_items_untouched(self):
        self.serve(0)
        ops, report = self.run_check(self.items, plan=self.plan)
        self.assertEqual(ops, {})
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 untouched)"])

    def test_hand_ticks_distinguish_zero_served_from_no_queue(self):
        for queue, message in (({}, "nothing found in the records"), ({DAY.isoformat(): 0}, "no cards served")):
            with self.subTest(queue=queue):
                self.serve(0, queue=queue)
                ops, _ = self.run_check([dict(row, completed=True) for row in self.items], plan=self.plan)
                for row in self.items:
                    self.assertEqual(ops[row["id"]]["body"], "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n" + message)

    def test_hand_ticked_items_keep_the_score(self):
        self.serve(1)
        ops, report = self.run_check([dict(row, completed=True) for row in self.items], plan=self.plan)
        header = "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n"
        self.assertEqual(ops["e"]["body"], header + "1 answered · " + self.ENDGAME_ONE)
        self.assertEqual(ops["l"]["body"], header + "1 answered · " + self.LINES_ONE)
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 ticked)"])

    def test_missing_modes_are_reported_and_leave_the_items_untouched(self):
        ops, failed = {}, set()
        with contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_puzzles(self.plan, {"closed_through": "2026-11-30"}, self.items, ops, TODAY, CONFIG, failed_modes=failed)
        self.assertEqual(ops, {})
        self.assertEqual(failed, {"endgame", "lines"})
        self.assertEqual(report, ["puzzles: endgame unavailable (not on the board yet)", "puzzles: lines unavailable (not on the board yet)",
                                  "puzzles: 2026-12-01..2026-12-01 checked (2 untouched)"])

    def test_default_plan_checks_only_the_original_drills(self):
        items = [item("t", "Threat quiz x10"), item("s", "Safety check x10"), item("d", "Mistake review"), item("f", "Forcing scan ×10")]
        ops = {}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            report = cd.check_puzzles(PLAN, {"closed_through": "2026-11-30"}, items + self.items, ops, TODAY, CONFIG)
        self.assertEqual(self.board.calls, ["threats", "safety", "deck", "scan"])
        self.assertEqual(out.getvalue(), "puzzles 12/1 Threat quiz x10 -> done\npuzzles 12/1 Safety check x10 -> untouched\n"
                         "puzzles 12/1 Mistake review -> done\npuzzles 12/1 Forcing scan ×10 -> untouched\n")
        self.assertEqual(report, ["puzzles: 2026-12-01..2026-12-01 checked (2 done, 2 untouched)"])
        self.assertEqual(set(ops), {"t", "d"})

    def test_drill_items_are_not_carried(self):
        for row in self.items:
            self.assertIsNone(cd.stream_of(row, CONFIG))
        deleted, report = cd.settle_undone(self.plan, [DAY], self.items, {}, CONFIG, set(), {}, set(), set())
        self.assertEqual(deleted, {"e": DAY.isoformat(), "l": DAY.isoformat()})
        self.assertEqual((self.items, report), ([], []))


class AttemptsCallTest(unittest.TestCase):
    # The board's `attempts` command is replaced by fixtures/attempts_stub.py, so no test starts uv.
    def use(self, behaviour, timeout=20):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(cd, "ATTEMPTS_COMMAND", (sys.executable, "-I", ATTEMPTS_STUB, behaviour, "--mode")))
        stack.enter_context(mock.patch.object(cd, "ATTEMPTS_TIMEOUT", timeout))
        self.addCleanup(stack.close)

    def test_close_day_imports_only_local_modules_and_the_standard_library(self):
        root = Path(__file__).resolve().parent
        stdlib = Path(sysconfig.get_path("stdlib")).resolve()
        pending = [root / "close_day.py"]
        checked = set()
        while pending:
            path = pending.pop()
            if path in checked:
                continue
            checked.add(path)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
                if isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    modules = [alias.name for alias in node.names]
                else:
                    continue
                for module in modules:
                    name = module.split(".")[0]
                    local = root / f"{name}.py"
                    if local.is_file():
                        pending.append(local)
                        continue
                    spec = importlib.util.find_spec(name)
                    origin = spec.origin if spec else None
                    if origin in ("built-in", "frozen"):
                        continue
                    message = f"{path.name}:{node.lineno} imports {module} ({origin})"
                    self.assertIsNotNone(origin, message)
                    source = Path(origin).resolve()
                    self.assertTrue(source.is_relative_to(stdlib), message)
                    self.assertFalse({"site-packages", "dist-packages"}.intersection(source.parts), message)

    def test_endgame_and_lines_commands_pass_the_mode_to_the_board(self):
        self.use("ok")
        for mode in ("endgame", "lines"):
            with self.subTest(mode=mode), mock.patch.object(cd.subprocess, "run", wraps=subprocess.run) as run:
                with self.assertRaisesRegex(ValueError, "^not on the board yet$"):
                    cd.load_attempts(mode)
                run.assert_called_once_with(cd.ATTEMPTS_COMMAND + (mode,), capture_output=True, text=True, timeout=cd.ATTEMPTS_TIMEOUT)

    def test_the_board_answer_is_read_as_docs_and_records(self):
        self.use("ok")
        self.assertEqual(
            cd.load_attempts("scan"), {"mode": "scan", "docs": {"scn-1": {"pid": "scn-1", "history": []}}, "records": {"scn-1": {"id": "scn-1"}}}
        )

    def test_a_quiz_the_board_lacks_reads_as_not_on_the_board_yet(self):
        self.use("ok")
        with self.assertRaisesRegex(ValueError, "^not on the board yet$"):
            cd.load_attempts("deck")

    def test_a_failing_call_reports_its_last_error_line(self):
        self.use("fail")
        with self.assertRaisesRegex(ValueError, "^RuntimeError: made-up failure$"):
            cd.load_attempts("scan")

    def test_output_that_is_not_json_or_answers_another_quiz_is_refused(self):
        self.use("garbage")
        with self.assertRaises(ValueError):
            cd.load_attempts("scan")
        self.use("other")
        with self.assertRaisesRegex(ValueError, "^the board answered for 'scan'$"):
            cd.load_attempts("threats")

    def test_a_slow_board_times_out_and_the_check_reports_it(self):
        self.use("slow", timeout=0.5)
        ops = {}
        with contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_puzzles(PLAN, {"closed_through": "2026-11-30"}, [item("f", "Forcing scan ×10")], ops, TODAY, CONFIG)
        self.assertEqual(ops, {})
        self.assertTrue(report[0].startswith("puzzles: scan unavailable (Command "), report[0])
        self.assertTrue(report[0].endswith("timed out after 0.5 seconds)"), report[0])


def made_up_game(url, end_time, white, black, accuracies=None, clocks=(), time_control="900+10"):
    pgn = '[Event "Training game"]\n[ECOUrl "https://www.chess.com/openings/Scandinavian-Defense"]\n\n'
    pgn += " ".join(f"{{[%clk 0:{minutes:02d}:{seconds:02d}]}}" for minutes, seconds in clocks)
    game = {"url": url, "end_time": end_time, "time_class": "rapid", "rules": "chess", "white": white, "black": black, "pgn": pgn}
    if time_control:
        game["time_control"] = time_control
    if accuracies:
        game["accuracies"] = accuracies
    return game


class GameTest(unittest.TestCase):
    def test_environment_can_override_the_plan_player(self):
        plan = dict(PLAN, chess_com_user="")
        with mock.patch.dict(os.environ, CHESSCOM_USERNAME=" example_player "):
            self.assertEqual(cd.settings(plan)["user"], "example_player")
        self.assertEqual(cd.settings(PLAN)["user"], "example_player")

    def games(self):
        start = datetime.datetime(2026, 12, 1, 3, tzinfo=ZONE).timestamp()
        clocks = [(14, 0)] * 80
        clocks[19], clocks[39], clocks[59], clocks[79] = (13, 20), (9, 5), (6, 45), (2, 30)
        earlier = made_up_game(
            "https://www.chess.com/game/live/900000000005",
            start - 3600,
            {"username": "example_player", "rating": 700, "result": "timeout"},
            {"username": "opponent_1", "rating": 690, "result": "win"},
        )
        checked = made_up_game(
            "https://www.chess.com/game/live/900000000004",
            start + 3600,
            {"username": "opponent_2", "rating": 710, "result": "resigned"},
            {"username": "example_player", "rating": 708, "result": "win"},
            {"white": 85.0, "black": 91.5},
            clocks,
        )
        return earlier, checked

    def test_game_block_is_english_under_the_configured_header(self):
        earlier, checked = self.games()
        self.assertEqual(
            cd.game_block(checked, earlier, DAY, CONFIG),
            "[Result · 12/1 auto-checked]\n"
            "Win (opponent's resignation) · Black\n"
            "Rating 700 → 708 (+8) · opponent 710\n"
            "Opening Scandinavian Defense\n"
            "Clock move 10 13:20 (target 14 min) · move 20 9:05 (target 10 min) · move 30 6:45 (target 6 min) · "
            "move 40 2:30 (target 3 min)\n"
            "Accuracy 91.5 (opponent 85.0)\n"
            "https://www.chess.com/game/live/900000000004",
        )
        self.assertEqual(cd.game_outcome({"result": "repetition"}, {"result": "repetition"}), "Draw (repetition)")
        self.assertEqual(cd.game_outcome({"result": "checkmated"}, {"result": "win"}), "Loss (checkmate)")

    def test_clock_targets_only_for_the_configured_time_control(self):
        earlier, checked = self.games()
        # A 10+0 rapid game keeps its clock at the checkpoints but gets no targets, which are set for 15+10.
        other = dict(checked, time_control="600")
        self.assertIn(
            "\nClock move 10 13:20 · move 20 9:05 · move 30 6:45 · move 40 2:30\n",
            cd.game_block(other, earlier, DAY, CONFIG),
        )
        # Without the JSON field, the PGN TimeControl header decides.
        header_only = dict(checked, pgn='[TimeControl "900+10"]\n' + checked["pgn"])
        del header_only["time_control"]
        self.assertIn("move 10 13:20 (target 14 min)", cd.game_block(header_only, earlier, DAY, CONFIG))

    def test_game_items_with_tied_creation_dates_are_filled_in_slot_order(self):
        earlier, checked = self.games()
        first = item("one", "Rapid game 1", slot=0)
        twin = item("two", "Rapid game 1", slot=3)
        ops = {}
        with mock.patch.object(cd, "fetch_rapid_games", lambda months, user: [earlier, checked]), contextlib.redirect_stdout(io.StringIO()):
            cd.check_games(PLAN, {"closed_through": "2026-11-30"}, [twin, first], ops, TODAY, CONFIG)
        self.assertEqual(sorted(ops), ["one"])

    def test_a_game_item_with_a_legacy_name_is_filled(self):
        earlier, checked = self.games()
        ops = {}
        state = {"closed_through": "2026-11-30"}
        slot = item("g", "Rapid game one (old name)")
        with mock.patch.object(cd, "fetch_rapid_games", lambda months, user: [earlier, checked]), contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_games(PLAN, state, [slot], ops, TODAY, CONFIG)
        self.assertEqual(report, ["games: 2026-12-01..2026-12-01 checked, 1 item(s) filled"])
        self.assertTrue(ops["g"]["completed"])
        self.assertIn("\n\n[Result · 12/1 auto-checked]\nWin (opponent's resignation) · Black", ops["g"]["body"])
        self.assertEqual(state["closed_through"], "2026-12-01")

    def check_with_extra_game_item(self, list_name, url_suffix=""):
        first, second = self.games()
        first["end_time"] = second["end_time"] - 60
        url = second["url"]
        slot = item("slot", "Rapid game 1")
        extra = item("extra", "Extra rapid game", notes=f"[Result · 12/1 done]\nWin · Black\n{url}{url_suffix}")
        extra["list"] = list_name
        original = extra.copy()
        ops = {}
        state = {"closed_through": "2026-11-30"}
        with mock.patch.object(cd, "fetch_rapid_games", return_value=[first, second]), contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_games(PLAN, state, [slot, extra], ops, TODAY, CONFIG)
        self.assertEqual(set(ops), {"slot"})
        self.assertEqual(extra, original)
        return report, url

    def test_an_extra_game_item_covers_the_game_in_its_notes(self):
        report, _ = self.check_with_extra_game_item(LISTS["games"])
        self.assertEqual(report, ["games: 2026-12-01..2026-12-01 checked, 1 item(s) filled"])

    def test_an_extra_game_item_with_a_longer_game_id_leaves_the_game_uncovered(self):
        report, url = self.check_with_extra_game_item(LISTS["games"], url_suffix="0")
        self.assertIn(f"games: 2026-12-01 has 1 rapid game(s) with no item: {url}", report)

    def test_an_extra_game_item_on_the_general_list_leaves_the_game_uncovered(self):
        report, url = self.check_with_extra_game_item(LISTS["general"])
        self.assertIn(f"games: 2026-12-01 has 1 rapid game(s) with no item: {url}", report)

    def test_the_day_window_follows_the_configured_timezone_and_start(self):
        config = cd.settings(dict(PLAN, timezone="America/New_York", day_start_hour=4))
        start, end = cd.game_window(DAY, config)
        expected = datetime.datetime(2026, 12, 1, 4, tzinfo=zoneinfo.ZoneInfo("America/New_York"))
        self.assertEqual((start, end - start), (expected.timestamp(), 86400))
        self.assertEqual(cd.local_day("2026-12-01T08:59:00.000Z", config["timezone"]), datetime.date(2026, 12, 1))


class TitleTest(unittest.TestCase):
    def test_title_families_parse_in_primary_and_legacy_forms(self):
        self.assertEqual(cd.count_pool("Chess King: Attack 10 tasks (made-up 30~40)", CONFIG), "attack")
        self.assertEqual(cd.count_pool("Chess King: Offense 10 problems", CONFIG), "attack")
        self.assertEqual(cd.count_pool("Chess King: Mixed defense 10 tasks (40~50)", CONFIG), "defense")
        self.assertEqual(cd.count_pool("Chess King 10 tasks ①", CONFIG), "any")
        self.assertEqual(cd.count_pool("Chess King 10 problems ②", CONFIG), "any")
        self.assertIsNone(cd.count_pool("Chess King: Defense Level 3 #1~10", CONFIG))
        self.assertEqual(cd.round_size("Chess King: Offense 7 problems", CONFIG), 7)
        self.assertEqual(cd.round_size("Chess King: Attack (no count)", CONFIG), cd.DEFAULT_ROUND_SIZE)
        self.assertEqual(cd.defense_range(item("r", "Chess King: Defense Level 3 #1~10"), CONFIG), (3, 1, 10))
        self.assertEqual(cd.defense_range(item("r", "Chess King: Defence Level 4 #5"), CONFIG), (4, 5, 5))
        self.assertEqual(cd.defense_range(item("r", "Chess King: Defense Level 3 2 left (#1~3)"), CONFIG), (3, 1, 3))
        self.assertIsNone(cd.defense_range(item("r", "Chess King: Defense Level 9 #1~10"), CONFIG))
        self.assertTrue(cd.is_chess_king(item("r", "Chess King 10 tasks ①"), CONFIG))
        self.assertTrue(add_days.is_placeholder("Chess King 10 problems ②", CONFIG))
        self.assertFalse(add_days.is_placeholder("Chess King: Attack 10 tasks", CONFIG))

    def test_partial_titles_are_written_in_the_primary_form(self):
        ops = {}
        count = item("c", "Chess King: Mixed 10 problems")
        taken = [{"id": n, "progress": 1.0} for n in range(3)]
        self.assertEqual(cd.settle_count(count, taken, 10, ops, None, CONFIG), "partial")
        self.assertEqual(ops["c"]["newName"], "Chess King: Mixed 7 tasks (left)")
        self.assertTrue(ops["c"]["body"].startswith("link\n\n[Progress · 12/1] 3/10 solved\nclean 3/3 · average score 1.00 (max 1.0)"))
        ranged = item("r", "Chess King: Defense Level 3 #1~3")
        positions = {
            1: {"pos": 1, "id": 11, "solved": False, "progress": 0},
            2: {"pos": 2, "id": 12, "solved": True, "progress": 0.5, "line": ["Kh1"]},
            3: {"pos": 3, "id": 13, "solved": False, "progress": 0},
        }
        verdict = cd.settle_range(ranged, (3, 1, 3), positions, (40, 0.75), {"98/12"}, ops, DAY, CONFIG)
        self.assertEqual(verdict, "partial")
        self.assertEqual(ops["r"]["newName"], "Chess King: Defense Level 3 2 left (#1~3)")
        self.assertEqual(
            ops["r"]["body"],
            "link\n\n[Solved ahead · 12/1] 1/3 solved\nclean 0/1 · average score 0.50 (max 1.0)\n"
            "same level so far: average 0.75\nmissed #2 (id 12, 0.50) answer: King h1 (Kh1)",
        )

    def test_result_blocks_are_written_in_the_primary_form_and_read_in_any_form(self):
        progress = "[Progress · 12/1] 6/10 solved"
        result = "[Result · 12/1 auto-checked]"
        for notes in (progress, "[Partial · 12/1] 6/10 solved"):
            self.assertFalse(cd.has_result_block(item("x", "t", notes=notes), CONFIG), notes)
        for notes in (result, progress + "\n\n" + result):
            self.assertTrue(cd.has_result_block(item("x", "t", notes=notes), CONFIG), notes)
        self.assertTrue(cd.has_result_block(item("x", "t", notes="a\n\n[Outcome · 12/1 auto-checked]"), CONFIG))
        self.assertFalse(cd.has_result_block(item("x", "t", notes="a\n\n[Solved ahead · 12/1] 1/3 solved"), CONFIG))
        ops = {}
        done = item("d", "Chess King: Attack 10 tasks")
        cd.finish_round(done, ops, [], None, None, True, CONFIG)
        self.assertEqual(ops["d"]["body"], "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\nnothing found in the records")

    def test_needs_result_respects_completion_blocks_and_lookback(self):
        lookback = TODAY - datetime.timedelta(days=cd.LOOKBACK_DAYS)
        earlier = lookback - datetime.timedelta(days=1)
        progress = "[Progress · 12/1] 6/10 solved"
        result = "[Result · 12/1 auto-checked]"
        both = progress + "\n\n" + result
        for completed, day, notes, expected in (
            (True, lookback, progress, True),
            (True, DAY, result, False),
            (True, DAY, both, False),
            (True, earlier, progress, False),
            (False, earlier, progress, True),
            (False, earlier, result, True),
            (False, earlier, both, True),
        ):
            with self.subTest(completed=completed, day=day, notes=notes):
                row = item("p", "Chess King: Mixed defense 4 tasks (left)", day, completed, notes)
                self.assertEqual(cd.needs_result(row, lookback, CONFIG), expected)

    def test_move_text_is_english(self):
        self.assertEqual(cd.line_text(["Rxe7+", "Kxe7", "exd8=Q#"]), "Rook takes e7 check (Rxe7+) → King takes e7 (Kxe7) → Pawn takes d8 promotes to Queen mate (exd8=Q#)")
        self.assertEqual(cd.line_text(["O-O", "…"]), "castles (O-O) → …")


class StreamTest(unittest.TestCase):
    def test_settings_requires_the_video_course_and_book_markers(self):
        for key in ("video", "course", "book"):
            with self.subTest(key=key):
                markers = dict(MARKERS, sun_lesson=["(optional) Lesson:"])
                del markers[key]
                with self.assertRaises(KeyError) as missing:
                    cd.settings(dict(PLAN, markers=markers))
                self.assertEqual(missing.exception.args, (key,))

    def test_an_optional_lesson_has_no_stream_without_the_sunday_marker(self):
        markers = dict(MARKERS)
        markers.pop("sun_lesson", None)
        config = cd.settings(dict(PLAN, markers=markers))
        lesson = item("lesson", "(optional) Lesson: sample", day=datetime.date(2026, 12, 6))
        self.assertIsNone(cd.stream_of(lesson, config))

    def test_one_shift_fills_chess_king_and_video_openings_in_their_own_lists(self):
        third, fourth = datetime.date(2026, 12, 3), datetime.date(2026, 12, 4)
        items = [item("round", "Chess King: sample", day=third, notes="Practice"),
                 item("v1", "Video: first", day=third, notes="First notes"),
                 item("v2", "Video: second", day=fourth, notes="Second notes")]
        ahead = {"openings": [TODAY], "partial": 1}
        openings = {"commute_video": [(TODAY, "Videos")]}
        plan = dict(PLAN, queues={"commute_video": [{"name": "Video: next", "body": "Next notes"}]})
        additions = []
        with contextlib.redirect_stdout(io.StringIO()):
            lines = cd.shift_streams(plan, {}, items, {}, additions, TODAY, ahead, CONFIG, openings_by_stream=openings)
        self.assertEqual(additions, [
            (TODAY.isoformat(), "Chess King: sample", "Practice", "Chess King"),
            (TODAY.isoformat(), "Video: first", "First notes", "Videos"),
        ])
        self.assertEqual([line for line in lines if line.startswith(("ck-ahead:", "done-ahead:"))], [
            "done-ahead: commute_video 1 re-dated, 2 pulled forward",
            "ck-ahead: 1 done early, 1 partial, pulled 1 round(s) forward",
        ])
        self.assertEqual(openings, {"commute_video": [(TODAY, "Videos")]})
        self.assertEqual(ahead, {"openings": [TODAY], "partial": 1})

    def test_stream_prefixes_in_any_form(self):
        saturday = datetime.date(2026, 12, 5)
        self.assertEqual(cd.stream_of(item("v", "Video: made up"), CONFIG), "commute_video")
        self.assertEqual(cd.stream_of(item("v", "Clip: made up"), CONFIG), "commute_video")
        self.assertEqual(cd.stream_of(item("l", "Class: made up"), CONFIG), "weekday_lesson")
        self.assertEqual(cd.stream_of(item("l", "Lesson: made up", day=saturday), CONFIG), "sat_lesson")
        self.assertEqual(cd.stream_of(item("b", "Tactics book p.41~60"), CONFIG), "sat_book")
        self.assertEqual(cd.stream_of(item("k", "Chess King: Attack 10 tasks"), CONFIG), cd.CK_CARRY)
        self.assertIsNone(cd.stream_of(item("g", "Rapid game 1"), CONFIG))

    def test_carried_items_get_the_primary_marker(self):
        past = item("p", "Video: not watched", notes="https://example.com/v")
        slot = item("s", "Video: next one", day=TODAY, notes="https://example.com/w")
        ops, additions, state = {}, [], {}
        items = [past, slot]
        with contextlib.redirect_stdout(io.StringIO()):
            lines = cd.shift_streams(PLAN, state, items, ops, additions, TODAY, None, CONFIG)
        self.assertEqual(ops["s"], {"id": "s", "newName": "Video: not watched", "body": "https://example.com/v\n(moved from 12/1)"})
        self.assertEqual(state["carry"]["commute_video"], [{"name": "Video: next one", "body": "https://example.com/w"}])
        self.assertEqual(lines, ["shift: commute_video moved 1 past item(s) across 1 slot(s), 1 to carry"])

    def test_a_carried_placeholder_in_a_legacy_form_takes_the_slot_name(self):
        state = {"carry": {"ck": [{"name": "Chess King 10 problems ②", "body": "carried body"}]}}
        rows = add_days.build_day(PLAN, state, DAY, CONFIG)
        self.assertIn(("2026-12-01", "Chess King 10 tasks ①", "carried body", "Chess King", 5), rows)
        self.assertIn(("2026-12-01", "Chess King 10 tasks ②", "c", "Chess King", 6), rows)


class LegacyNameTest(unittest.TestCase):
    def test_old_constants_stay_importable_from_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "plan.json")
            cd.save_json(path, PLAN)
            cd.plan_settings.cache_clear()
            self.addCleanup(cd.plan_settings.cache_clear)
            with mock.patch.object(cd, "PLAN_PATH", path):
                self.assertEqual(cd.KST, zoneinfo.ZoneInfo("Asia/Seoul"))
                self.assertEqual(cd.DAY_START_HOUR, 3)
                self.assertEqual(cd.CLOCK_CHECKPOINTS, ((10, 14), (20, 10), (30, 6), (40, 3)))
                self.assertEqual(cd.CLOCK_TIME_CONTROL, "900+10")
                self.assertEqual(cd.CHESS_COM_USER, "example_player")
                from close_day import KST

                self.assertEqual(KST, zoneinfo.ZoneInfo("Asia/Seoul"))
        with self.assertRaises(AttributeError):
            cd.NOT_A_SETTING


NODE = shutil.which("node")
HARNESS = os.path.join(FIXTURES, "ck_browser.cjs")
BROWSER = os.path.join(FIXTURES, "ck_browser.json")
STUB = os.path.join(FIXTURES, "explain_stub.py")
MADE_UP_FEN = "6k1/5ppp/8/8/8/1q6/5PPP/3R2K1 w - - 0 30"


def solve(task_id, progress, line=None, task=None, course=98, lesson=57):
    entry = {"course": course, "lesson": lesson, "chapter": 51, "id": task_id, "progress": progress, "line": line}
    if task:
        entry["task"] = task
    return entry


def ect_counts(solved=0):
    return {f"26/{n}": solved if n == 3 else 0 for n in range(2, 71) if n not in (18, 30, 39, 50, 69)}


def ck_result(new, themes=None):
    return {"ok": True, "allAttack": ect_counts(), "at": "2026-12-01T18:12:00.000Z", "new": new, "ranges": [], "lessonStats": {}, "themes": themes or {},
            "pool": {"new": {}, "lessons": 2}, "poolError": None}


def mate_result(solves, themes=None):
    mate = {f"{course}/{lesson}": [0, 1] for course, lessons in cd.MATE_DEFENSE_LESSONS.items() for lesson in lessons}
    for solve in solves:
        if cd.is_mate_defense(solve):
            counts = mate[f"{solve['course']}/{solve['lesson']}"]
            counts[0] += 1
            counts[1] = max(counts)
    return dict(ck_result(solves, themes), mate=mate, mateError=None)


@unittest.skipUnless(NODE, "node is not installed")
class SnippetTest(unittest.TestCase):
    def test_public_snippets_contain_no_player_state(self):
        full = Path(__file__).with_name("ck_snippet.js")
        misses = Path(__file__).with_name("ck_misses_snippet.js")
        self.assertEqual(full.read_text(encoding="utf-8"), cd.render_snippet(True, {}, [], []))
        self.assertIn("const MISSES = [];", misses.read_text(encoding="utf-8"))
        for path in (full, misses):
            done = subprocess.run([NODE, HARNESS, path, BROWSER], capture_output=True, text=True, timeout=60, check=True)
            result = json.loads(done.stdout)
            self.assertTrue(result["ok"])
            if path == full:
                self.assertTrue(result["full"])
                self.assertIn("98/57", result["lessons"])
            else:
                self.assertEqual(result["misses"], [])
                self.assertEqual(json.loads(done.stderr.splitlines()[0]), [])
                self.assertIn("fetchTask calls: 0", done.stderr)

    # Runs the real rendered snippet in Node against a fake tasks page (fixtures/ck_browser.cjs);
    # the courses, task ids and positions in fixtures/ck_browser.json are made up.
    def run_snippet(self, known, ranges, misses):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "snippet.js")
            with open(path, "w", encoding="utf-8") as f:
                f.write(cd.render_snippet(False, known, ranges, misses))
            done = subprocess.run([NODE, HARNESS, path, BROWSER], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_close_readout_adds_themes_and_miss_records(self):
        known = {"24/3": [970101, 970102], "24/82": [970403], "24/95": [970201], "24/96": [970503], "98/57": [970301],
                 "42/85": [980101, 980102], "104/3": [980201], "9/3": [980301]}
        result = self.run_snippet(known, [{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": True}], [])
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            [(s["course"], s["chapter"], s["id"], s["progress"], s["line"], "task" in s) for s in result["new"]],
            [
                (24, 90, 970202, 1, None, False),
                (24, 90, 970203, 0.8, ["Nf5", "gxf5", "Qg3+", "…"], False),
                # 0.7 is not below the deck score, so no task record.
                (24, 90, 970205, 0.7, ["Nf5", "gxf5"], False),
                (98, 51, 970302, 0.5, ["Rd8#"], True),
                (98, 51, 970303, 0.5, ["Qxh7+", "Kxh7", "Rh3+", "…"], True),
                (98, 51, 970304, 1, None, False),
            ],
        )
        # Each new solve carries its task's totalPoints, the difficulty an extra round's band is named from.
        self.assertEqual([s["points"] for s in result["new"]], [10, 10, 10, 10, 10, 10])
        # Captions under the two id-0 wrappers, joined from chapter to lesson.
        self.assertEqual(result["themes"], {"24/95": "Topic B › Part 1 › Level 13", "98/57": "Topic C › Level 3"})
        mate = result["new"][3]["task"]
        self.assertEqual(mate["fen"], MADE_UP_FEN)
        self.assertEqual(mate["refutations"], [[0, -520, ["h3", "Qxd1+", "Kh2"]], [0, -29999, ["Kf1", "Qxd1#"]]])
        swing = result["new"][4]["task"]
        self.assertEqual(swing["line"], ["Qxh7+", "Kxh7", "Rh3+", "Kg8", "Rh8#"])
        # A refutation keeps at most 4 moves and drops its own sub-lines; a nested line without the
        # refutation mark is skipped; ply counts the main-line moves before the branch.
        self.assertEqual(swing["refutations"], [[0, -150, ["Re8+", "Rxe8", "Qd1+", "Qxd1"]], [2, -80, ["Rf3", "Ra1+"]]])
        self.assertEqual(result["ranges"][0]["tasks"][1], [2, 970302, True, 0.5, ["Rd8#"]])
        self.assertEqual(result["lessonStats"], {"98/57": [4, 0.75]})

    def test_fresh_mate_solves_use_only_listed_lessons_and_skip_known_tasks(self):
        result, _ = self.run_page({}, known={"42/85": [980101]})
        mate = [s for s in result["new"] if s["course"] in (42, 104, 9)]
        self.assertEqual([(s["course"], s["lesson"], s["id"]) for s in mate],
                         [(42, 85, 980102), (104, 3, 980201), (9, 3, 980301)])
        self.assertEqual((mate[0]["progress"], mate[0]["line"], mate[0]["task"]["line"]), (0.5, ["Rd8#"], ["Rd8#"]))
        self.assertEqual(result["themes"]["42/85"], "Practice 42 › Lesson 85")

    def test_mate_counts_cover_all_listed_lessons(self):
        result, _ = self.run_page({})
        counts = {f"{course}/{lesson}": [0, 1] for course, lessons in
                  [(42, range(85, 92)), (104, range(3, 8)), (9, range(3, 7))] for lesson in lessons}
        counts.update({"42/85": [2, 2], "104/3": [1, 1], "9/3": [1, 1]})
        self.assertEqual((result["mate"], result["mateError"]), (counts, None))

    def test_failed_mate_task_list_keeps_the_other_courses(self):
        options = dict(ranges=[{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": True}], attack_chapters=[80, 90])
        with mock.patch.dict(cd.MATE_DEFENSE_LESSONS, clear=True):
            baseline, _ = self.run_page({}, **options)
        result, _ = self.run_page({"hang": ["104/3"]}, timeout_ms=100, **options)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["mate"], result["mateError"]), (None, "fetchTask timeout 104/3/-1"))
        for key in ("new", "themes", "ranges", "lessonStats", "pool", "poolError", "attackPool", "attackPoolError"):
            self.assertEqual(result[key], baseline[key], key)

    def test_mate_course_page_error_keeps_other_courses_and_pools(self):
        options = dict(ranges=[{"course": 98, "lesson": 57, "from": 1, "to": 3}], attack_chapters=[80, 90])
        with mock.patch.dict(cd.MATE_DEFENSE_LESSONS, clear=True):
            baseline, _ = self.run_page({}, **options)
        result, _ = self.run_page({"pageErrors": {"104": "course 104 unavailable"}}, **options)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["mate"], result["mateError"]), (None, "course 104 unavailable"))
        for key in ("new", "themes", "ranges", "lessonStats", "pool", "poolError", "attackPool", "attackPoolError"):
            self.assertEqual(result[key], baseline[key], key)

    def test_slow_mate_course_pages_preserve_both_pool_budgets(self):
        changes = {"elapsed": {"page/42": 30000, "page/104": 25001}}
        with mock.patch.dict(cd.MATE_DEFENSE_LESSONS, clear=True):
            baseline, _ = self.run_page(changes, attack_chapters=[80, 90])
        result, _ = self.run_page(changes, attack_chapters=[80, 90])
        self.assertIsNone(result["mateError"])
        for key in ("pool", "poolError", "attackPool", "attackPoolError"):
            self.assertEqual(result[key], baseline[key], key)

    def test_missing_listed_mate_lesson_discards_mate_entries(self):
        courses = json.loads(Path(BROWSER).read_text())["courses"]
        chapter = courses["104"][0]
        chapter["subItems"] = [leaf for leaf in chapter["subItems"] if leaf["item"]["id"] != 7]
        result, _ = self.run_page({"courses": courses})
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["mate"], result["mateError"]), (None, "lesson missing: 104/7"))
        self.assertTrue(all(s["course"] in (24, 98) for s in result["new"]))
        self.assertTrue(all(key.startswith(("24/", "98/")) for key in result["themes"]))

    def test_missing_mate_task_list_discards_mate_entries(self):
        result, _ = self.run_page({"missingTaskList": "104/3"})
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["mate"], result["mateError"]), (None, "task list missing: 104/3"))
        self.assertTrue(all(s["course"] in (24, 98) for s in result["new"]))
        self.assertTrue(all(key.startswith(("24/", "98/")) for key in result["themes"]))

    def test_mate_tree_record_and_line_errors_are_isolated(self):
        fixture = json.loads(Path(BROWSER).read_text())
        del fixture["courses"]["104"]
        for changes, reason in [
            ({"courses": fixture["courses"]}, "course 104: courseData items not found"),
            ({"hang": ["42/980102"]}, "fetchTask timeout 42/85/980102"),
            ({"tasks": dict(fixture["tasks"], **{"42/980102": {"content": "<practice/>"}})}, "task line missing: 42/980102"),
        ]:
            with self.subTest(reason=reason):
                result, _ = self.run_page(changes, timeout_ms=100)
                self.assertTrue(result["ok"], result)
                self.assertEqual((result["mate"], result["mateError"]), (None, reason))
                self.assertTrue(all(s["course"] in (24, 98) for s in result["new"]))
                self.assertTrue(all(key.startswith(("24/", "98/")) for key in result["themes"]))

    def test_slow_mate_fetches_preserve_both_pool_budgets(self):
        changes = {"elapsed": {"42/85": 30000, "104/3": 25001}}
        with mock.patch.dict(cd.MATE_DEFENSE_LESSONS, clear=True):
            baseline, _ = self.run_page(changes, attack_chapters=[80, 90])
        result, _ = self.run_page(changes, attack_chapters=[80, 90])
        for key in ("pool", "poolError", "attackPool", "attackPoolError"):
            self.assertEqual(result[key], baseline[key], key)

    def test_full_readout_keeps_only_listed_mate_lessons(self):
        result, _ = self.run_page({}, full=True)
        self.assertEqual({k: v for k, v in result["lessons"].items() if k.split("/")[0] in ("42", "104", "9")},
                         {"42/85": {"980101": 1, "980102": 0.5}, "104/3": {"980201": 1}, "9/3": {"980301": 1}})

    def test_mate_misses_have_the_listed_lesson_caption(self):
        result, calls = self.run_page({}, misses=[[42, 85, 980102], [42, 151, 980102]])
        self.assertEqual((result["themes"], calls), ({"42/85": "Practice 42 › Lesson 85"}, 1))
        self.assertEqual([m["id"] for m in result["misses"]], [980102])

    def test_locked_mate_course_stops_before_any_fetch_task(self):
        result, calls = self.run_page({"courseAccess": {"42": False}}, known={"42/85": [980101]})
        self.assertEqual((result["reason"], calls), ("signed out", 0))
        self.assertEqual(result["error"], "signed out: isFullCourseAccess is false on course 42")

    def test_misses_mode_reads_only_the_listed_tasks(self):
        result = self.run_snippet({}, [], [[98, 57, 970302], [24, 95, 970299]])
        self.assertEqual(sorted(result), ["at", "failed", "misses", "ok", "themes"])
        self.assertEqual([(m["course"], m["lesson"], m["id"], m["task"]["line"]) for m in result["misses"]], [(98, 57, 970302, ["Rd8#"])])
        # 970299 has no task on the fake page, so it fails alone and the batch goes on.
        self.assertEqual([entry[:3] for entry in result["failed"]], [[24, 95, 970299]])
        self.assertEqual(result["themes"], {"98/57": "Topic C › Level 3"})

    def run_page(self, changes, known=None, ranges=(), misses=(), full=False, timeout_ms=None, attack_chapters=(), attack_cache=None):
        # Runs the snippet against a copy of the fake page with some fixture keys changed; returns the
        # result and how many fetchTask calls the page's client received.
        with open(BROWSER, encoding="utf-8") as f:
            fixture = dict(json.load(f), **changes)
        fixture["courses"].setdefault("26", self.ect_tree())
        snippet = cd.render_snippet(full, known or {}, list(ranges), list(misses), attack_chapters, attack_cache)
        if timeout_ms is not None:
            snippet = snippet.replace("const TIMEOUT_MS = 15000;", f"const TIMEOUT_MS = {timeout_ms};")
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: os.path.join(tmp, name) for name in ("snippet.js", "page.json")}
            with open(paths["snippet.js"], "w", encoding="utf-8") as f:
                f.write(snippet)
            with open(paths["page.json"], "w", encoding="utf-8") as f:
                json.dump(fixture, f)
            done = subprocess.run([NODE, HARNESS, paths["snippet.js"], paths["page.json"]], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.requests = json.loads(done.stderr.splitlines()[0])
        return json.loads(done.stdout), int(done.stderr.rsplit("fetchTask calls: ", 1)[1])

    @staticmethod
    def ect_tree(solved=False):
        chapters = [1, 18, 30, 39, 50, 69]
        tree = [{"item": {"id": n, "caption": f"Group {n}"}, "subItems": []} for n in chapters]
        for key in ect_counts():
            lesson = int(key.split("/")[1])
            index = max(i for i, chapter in enumerate(chapters) if chapter < lesson)
            tree[index]["subItems"].append({"item": {"id": lesson, "caption": f"Lesson {lesson}"},
                                            "tasksCount": {"total": 1, "solved": int(solved and lesson in (2, 3))}})
        return tree

    def ect_page(self):
        fixture = json.loads(Path(BROWSER).read_text())
        fixture["courses"]["26"] = self.ect_tree(True)
        fixture["taskLists"]["26/2"] = [dict(id=21, progress=1, totalPoints=42, isSolved=True)]
        fixture["taskLists"]["26/3"] = [dict(id=970302, progress=0.5, totalPoints=72, isSolved=True)]
        fixture["tasks"]["26/970302"] = fixture["tasks"]["98/970303"]
        return fixture

    def test_course_26_normal_full_misses_and_no_pool_scan(self):
        fixture = self.ect_page()
        fixture["courses"]["26"].append({"item": {"id": 99}, "tasksCount": {"total": 1, "solved": 1}})
        result, _ = self.run_page(fixture)
        self.assertIsNone(result["allAttackError"])
        self.assertEqual(result["allAttack"], dict(ect_counts(1), **{"26/2": 1}))
        self.assertEqual([r[1] for r in self.requests if r[0] == "page"], [24, 98, 42, 104, 9, 26])
        self.assertEqual([r[1] for r in self.requests if r[0] == "task" and r[1].startswith("26/")], ["26/2", "26/3", "26/970302"])
        a, b = [s for s in result["new"] if s["course"] == 26]
        self.assertEqual((a["id"], b["id"], b["points"], b["task"]["line"][0]), (21, 970302, 72, "Qxh7+"))
        self.assertEqual(result["themes"]["26/3"], "Group 1 › Lesson 3")
        result, _ = self.run_page(fixture, known={"26/3": [970302], "26/2": [21]})
        self.assertFalse(any(r[0] == "task" and r[1].startswith("26/") for r in self.requests))
        full, _ = self.run_page(fixture, full=True)
        self.assertEqual(full["lessons"]["26/3"], {"970302": 0.5})
        self.assertEqual(len(cd.all_attack_lessons(full["lessons"])), 64)
        result, calls = self.run_page(fixture, misses=[[26, 3, 970302]])
        self.assertEqual((calls, result["misses"][0]["task"], result["themes"]), (1, b["task"], {"26/3": "Group 1 › Lesson 3"}))

    def test_course_26_locked_alone_blocks_its_requests_and_keeps_other_courses(self):
        fixture = self.ect_page()
        result, _ = self.run_page(dict(fixture, courseAccess={"26": False}))
        self.assertIn("signed out", result["allAttackError"])
        self.assertEqual({s["course"] for s in result["new"]}, {24, 98, 42, 104, 9})
        self.assertFalse(any(r[0] == "task" and r[1].startswith("26/") for r in self.requests))

    def test_course_26_page_list_and_record_use_only_remaining_budget(self):
        fixture = self.ect_page()
        elapsed = {"page/98": 20000, "page/26": 12000, "26/2": 8000, "26/3": 3000}
        result, _ = self.run_page(dict(fixture, elapsed=elapsed))
        self.assertIsNone(result["allAttackError"])
        for request, limit in ((["page", 26, True], 15000), (["task", "26/2"], 13000),
                               (["task", "26/3"], 5000), (["task", "26/970302"], 2000)):
            self.assertEqual(self.requests[self.requests.index(request) - 1], ["abort" if request[0] == "page" else "timer", limit])
        for slow, skipped in (("page/26", ["task", "26/2"]), ("26/2", ["task", "26/3"]), ("26/3", ["task", "26/970302"])):
            result, _ = self.run_page(dict(fixture, elapsed={slow: 25000}))
            self.assertNotIn(skipped, self.requests)
            self.assertIn("budget", result["allAttackError"])
            self.assertFalse(any(s["course"] == 26 for s in result["new"]))

    def test_full_readout_isolates_course_26_after_reading_every_other_course(self):
        fixture = self.ect_page()
        expected = {
            "24/3": {"970101": 1, "970102": 1}, "24/82": {"970403": 1}, "24/96": {"970503": 1},
            "24/95": {"970201": 1, "970202": 1, "970203": 0.8, "970205": 0.7},
            "98/57": {"970301": 1, "970302": 0.5, "970303": 0.5, "970304": 1},
            "42/85": {"980101": 1, "980102": 0.5}, "104/3": {"980201": 1}, "9/3": {"980301": 1},
        }
        elapsed = {"24/3": 13000, "98/57": 13000, "page/26": 12000, "26/2": 8000, "26/3": 4999}
        result, _ = self.run_page(dict(fixture, elapsed=elapsed), full=True)
        self.assertTrue(result["ok"] and result["full"], result)
        self.assertIsNone(result["allAttackError"])
        self.assertEqual({k: v for k, v in result["lessons"].items() if not k.startswith("26/")}, expected)
        self.assertEqual(cd.all_attack_lessons(result["lessons"]), {
            **dict.fromkeys(ect_counts(), {}), "26/2": {"21": 1}, "26/3": {"970302": 0.5},
        })
        self.assertEqual(self.requests[-6:], [["abort", 15000], ["page", 26, True], ["timer", 13000], ["task", "26/2"],
                                             ["timer", 5000], ["task", "26/3"]])
        elapsed["26/3"] = 5001
        for changes, reason in (({"elapsed": elapsed}, "budget"),
                                ({"pageErrors": {"26": "offline"}}, "offline"),
                                ({"courseAccess": {"26": False}}, "signed out"),
                                ({"missingTaskList": "26/3"}, "task list missing")):
            with self.subTest(reason=reason):
                result, _ = self.run_page(dict(fixture, **changes), full=True)
                self.assertTrue(result["ok"] and result["full"], result)
                self.assertEqual(result["lessons"], expected)
                self.assertIn(reason, result["allAttackError"])
                if reason == "budget":
                    self.assertIn(["task", "26/3"], self.requests)

    def test_misses_give_course_26_its_own_budget_and_discard_a_stopped_batch(self):
        fixture = self.ect_page()
        fixture["tasks"]["26/21"] = fixture["tasks"]["98/970302"]
        misses = [[98, 57, 970302], [26, 3, 970302], [98, 57, 970303], [26, 2, 21]]
        elapsed = {"98/970302": 13000, "98/970303": 13000, "page/26": 12000, "26/970302": 8000}
        for duration in (4999, 5001):
            with self.subTest(duration=duration):
                elapsed["26/21"] = duration
                result, _ = self.run_page(dict(fixture, elapsed=elapsed), misses=misses)
                self.assertTrue(result["ok"], result)
                self.assertEqual(self.requests[-6:], [["abort", 15000], ["page", 26, True], ["timer", 13000],
                                                     ["task", "26/970302"], ["timer", 5000], ["task", "26/21"]])
                self.assertEqual([m["id"] for m in result["misses"] if m["course"] == 98], [970302, 970303])
                self.assertEqual(result["themes"]["98/57"], "Topic C › Level 3")
                ids = [m["id"] for m in result["misses"] if m["course"] == 26]
                if duration == 4999:
                    self.assertEqual((ids, result["failed"]), ([970302, 21], []))
                    self.assertEqual([[m["course"], m["lesson"], m["id"]] for m in result["misses"]], misses)
                    self.assertEqual(result["themes"]["26/3"], "Group 1 › Lesson 3")
                else:
                    self.assertEqual((ids, cd.all_attack_lessons(result["themes"])), ([], {}))
                    self.assertCountEqual([row[:3] for row in result["failed"]], misses[1::2])
                    self.assertTrue(all("budget" in row[3] for row in result["failed"]))

    def test_course_26_misses_stop_requesting_tasks_after_a_missing_record(self):
        misses = [[26, 2, 21], [26, 3, 970302]]
        result, _ = self.run_page(self.ect_page(), misses=misses)
        self.assertEqual([r for r in self.requests if r[0] == "task"], [["task", "26/21"]])
        self.assertEqual([row[:3] for row in result["failed"]], misses)
        self.assertEqual(result["misses"], [])

    def test_course_26_follows_both_pool_scans_with_its_own_budget(self):
        fixture = self.ect_page()
        ranges = [{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": False}]
        elapsed = {"24/95": 8000, "98/57": 8000, "98/58": 8000, "page/26": 1900, "26/2": 10000, "26/3": 10000}
        # Base spends 24 seconds on fresh solves, the range and the two scans.
        for duration in (3099, 3101):
            with self.subTest(duration=duration):
                elapsed["26/970302"] = duration
                result, _ = self.attack_page(dict(fixture, elapsed=elapsed), {}, ranges=ranges)
                self.assertTrue(result["ok"])
                self.assertEqual([r[1] for r in self.requests if r[0] in ("page", "task")],
                                 [24, 98, 42, 104, 9, "24/95", "98/57", "98/58", "24/81", "24/96", 26, "26/2", "26/3", "26/970302"])
                self.assertEqual(result["ranges"][0]["tasks"], [[1, 970301, True, 1, None], [2, 970302, True, 0.5, None],
                                                                [3, 970303, True, 0.5, None]])
                self.assertEqual(result["lessonStats"], {"98/57": [4, 0.75]})
                self.assertEqual((result["poolError"], result["attackPoolError"]), (None, None))
                self.assertEqual(result["pool"], {"new": {"10": 1, "30": 2, "40": 1}, "lessons": 2,
                                                  "chapters": {"51": {"10": 1}, "41": {"30": 2, "40": 1}}})
                self.assertEqual(result["attackPool"], {"chapters": [80, 90], "lessons": {
                    "81": {"chapter": 80, "solved": 0, "total": 2, "new": {"20": 1, "30": 1}},
                    "82": {"chapter": 80, "solved": 1, "total": 1, "new": {}},
                    "95": {"chapter": 90, "solved": 4, "total": 6, "new": {"10": 1}},
                    "96": {"chapter": 90, "solved": 1, "total": 3, "new": {"30": 1, "40": 1}},
                }})
                if duration == 3099:
                    self.assertIsNone(result["allAttackError"])
                    self.assertEqual([s["id"] for s in result["new"] if s["course"] == 26], [21, 970302])
                else:
                    self.assertIn("budget", result["allAttackError"])
                    self.assertIsNone(result["allAttack"])
                    self.assertFalse(cd.all_attack_lessons(result["themes"]))
                    self.assertEqual([s["course"] for s in result["new"]], [24])

    def test_course_26_incomplete_batches_leave_other_courses_and_cache_intact(self):
        fixture = self.ect_page()
        normal, _ = self.run_page(fixture, attack_chapters=[80, 90])
        tree = self.ect_tree(True)
        tree[0]["subItems"].pop()
        for changes in ({"hang": ["26/970302"]}, {"missingTaskList": "26/3"}, {"pageErrors": {"26": "offline"}},
                        {"courses": dict(fixture["courses"], **{"26": tree})},
                        {"taskLists": dict(fixture["taskLists"], **{"26/3": []})},
                        {"tasks": dict(fixture["tasks"], **{"26/970302": {"content": "<practice/>"}})}):
            result, _ = self.run_page(dict(fixture, **changes), timeout_ms=75, attack_chapters=[80, 90])
            self.assertTrue(result["ok"] and result["allAttackError"])
            self.assertIsNone(result["allAttack"])
            self.assertEqual(result["new"], [s for s in normal["new"] if s["course"] != 26])
            self.assertFalse(cd.all_attack_lessons(result["themes"]))
            for key in ("attackPool", "pool", "mate"):
                self.assertEqual(result[key], normal[key])
        result, _ = self.run_page(fixture, misses=[[26, 3, 970302], [26, 2, 21], [98, 57, 970302]])
        self.assertEqual([m["course"] for m in result["misses"]], [98])
        self.assertEqual(len(result["failed"]), 2)

    def test_a_signed_out_tab_returns_signed_out_before_any_fetch_task(self):
        # 12/2 ~16:20: the tab was signed out (isFullCourseAccess false, 0 solved everywhere) and every fetchTask
        # got a 422 that the client retried over 300 times. Every mode now stops before its first fetchTask.
        for mode in ({}, {"misses": [[98, 57, 970302]]}, {"full": True}):
            result, calls = self.run_page({"access": False}, known={"98/57": [970301]}, **mode)
            self.assertEqual((result["ok"], result["reason"], calls), (False, "signed out", 0), mode)
            self.assertEqual(result["error"], "signed out: isFullCourseAccess is false on course 24, 98, 42, 104, 9")
        result, calls = self.run_page({"access": None}, known={"98/57": [970301]})
        self.assertTrue(result["ok"], result)
        self.assertGreater(calls, 0)

    def test_the_close_readout_counts_new_tasks_per_difficulty_band_in_the_mixed_pool(self):
        # Course 98 topic lessons only: 98/57 has one unsolved 10-point task, 98/58 has 31, 38 and 45. The
        # "Difficulty level" subtree (59) repeats the same tasks, so its unsolved 70-point list is never read.
        known = {"24/3": [970101, 970102], "24/95": [970201], "98/57": [970301]}
        result, _ = self.run_page({}, known=known, ranges=[{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": True}])
        self.assertTrue(result["ok"], result)
        pool = result["pool"]
        self.assertEqual(pool["new"], {"10": 1, "30": 2, "40": 1})
        self.assertEqual(pool["lessons"], 2)
        self.assertEqual(pool["chapters"], {"51": {"10": 1}, "41": {"30": 2, "40": 1}})
        totals = Counter()
        for bands in pool["chapters"].values():
            totals.update(bands)
        self.assertEqual(totals, pool["new"])
        self.assertIsNone(result["poolError"])
        # A fully solved lesson has no New task, so its list is not fetched for the count.
        fixture = json.loads(Path(BROWSER).read_text(encoding="utf-8"))
        fixture["courses"]["98"][0]["subItems"][0]["subItems"][1]["subItems"][0]["tasksCount"]["solved"] = 3
        known["98/58"] = [970401, 970402, 970403]
        result, _ = self.run_page({"courses": fixture["courses"], "hang": ["98/58"]}, known=known, timeout_ms=100)
        self.assertEqual(result["pool"], {"new": {"10": 1}, "lessons": 1, "chapters": {"51": {"10": 1}, "41": {}}})

    def test_mixed_pool_budget_stop_discards_partial_counts(self):
        result, _ = self.run_page({"elapsed": {"98/57": 25001}}, known={"98/57": [970301, 970302, 970303, 970304]})
        self.assertIsNone(result["pool"])
        self.assertEqual(result["poolError"], "pool count stopped after 25 s")

    def attack_page(self, changes, cache, **kwargs):
        known = {"24/3": [970101, 970102], "24/82": [970403], "24/95": [970201, 970203, 970205], "24/96": [970503],
                 "98/57": [970301, 970302, 970303, 970304], "42/85": [980101, 980102], "104/3": [980201], "9/3": [980301]}
        return self.run_page(changes, known=known, attack_chapters=[80, 90], attack_cache=cache, timeout_ms=100, **kwargs)

    def test_attack_pool_reuses_lists_and_cache_and_fetches_changed_lessons(self):
        cache = {
            "81": {"chapter": 80, "solved": 0, "total": 2, "new": {"20": 2}},
            "82": {"chapter": 80, "solved": 0, "total": 1, "new": {"40": 1}},
            "95": {"chapter": 90, "solved": 4, "total": 6, "new": {"30": 2}},
            "96": {"chapter": 90, "solved": 0, "total": 3, "new": {"30": 1, "40": 2}},
        }
        result, calls = self.attack_page({"hang": ["24/81", "24/82"]}, cache)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["attackPoolError"])
        self.assertEqual(result["attackPool"], {"chapters": [80, 90], "lessons": {
            "81": cache["81"],
            "82": {"chapter": 80, "solved": 1, "total": 1, "new": {}},
            "95": {"chapter": 90, "solved": 4, "total": 6, "new": {"10": 1}},
            "96": {"chapter": 90, "solved": 1, "total": 3, "new": {"30": 1, "40": 1}},
        }})
        self.assertEqual([s["id"] for s in result["new"]], [970202])
        self.assertEqual(calls, 4)  # 24/95 for solves, 98/57 and 98/58 for the mixed pool, 24/96 for attack.

    def test_attack_pool_counts_cached_and_fetched_lists_even_after_the_mixed_pool_uses_the_budget(self):
        cache = {"96": {"chapter": 90, "solved": 1, "total": 3, "new": {"30": 1, "40": 1}}}
        result, calls = self.attack_page({"elapsed": {"24/95": 9000, "98/57": 8500, "98/58": 7501}}, cache)
        lessons = result["attackPool"]["lessons"]
        self.assertEqual(calls, 3)
        self.assertIsNone(result["attackPoolError"])
        self.assertEqual(lessons["81"], {"chapter": 80, "solved": 0, "total": 2, "new": None})
        self.assertEqual(lessons["82"]["new"], {})
        self.assertEqual(lessons["95"]["new"], {"10": 1})
        self.assertEqual(lessons["96"], cache["96"])

    def test_attack_pool_fills_uncounted_lessons_on_the_next_readout(self):
        result, calls = self.attack_page({"elapsed": {"98/57": 10000, "98/58": 10000, "24/81": 5001}}, {})
        lessons = result["attackPool"]["lessons"]
        self.assertIsNone(result["attackPoolError"])
        self.assertEqual(lessons["81"]["new"], {"20": 1, "30": 1})
        self.assertIsNone(lessons["96"]["new"])
        self.assertEqual(calls, 4)
        result, calls = self.attack_page({"hang": ["24/81"]}, lessons)
        self.assertIsNone(result["attackPoolError"])
        self.assertEqual(result["attackPool"]["lessons"]["81"], lessons["81"])
        self.assertEqual(result["attackPool"]["lessons"]["96"]["new"], {"30": 1, "40": 1})
        self.assertEqual(calls, 4)

    def test_attack_pool_fetch_failure_keeps_earlier_counts_and_the_rest_of_the_readout(self):
        ranges = [{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": False}]
        normal, _ = self.attack_page({}, {}, ranges=ranges)
        result, calls = self.attack_page({"hang": ["24/96"]}, {}, ranges=ranges)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["attackPoolError"], "fetchTask timeout 24/96/-1")
        self.assertEqual(calls, 5)
        expected = normal["attackPool"]
        expected["lessons"]["96"]["new"] = None
        self.assertEqual(result["attackPool"], expected)
        self.assertEqual(result["attackPool"]["lessons"]["81"]["new"], {"20": 1, "30": 1})
        for key in ("new", "ranges", "lessonStats", "themes", "pool", "poolError"):
            self.assertEqual(result[key], normal[key], key)
        self.assertEqual(result["pool"], {"new": {"10": 1, "30": 2, "40": 1}, "lessons": 2,
                                          "chapters": {"51": {"10": 1}, "41": {"30": 2, "40": 1}}})

    def test_a_fetch_task_timeout_stops_the_misses_batch(self):
        result, calls = self.run_page({"hang": ["98/970302"]}, misses=[[98, 57, 970302], [98, 57, 970303]], timeout_ms=50)
        self.assertEqual(([entry[:3] for entry in result["failed"]], result["misses"], calls), ([[98, 57, 970302]], [], 1))
        self.assertTrue(result["failed"][0][3].startswith("fetchTask timeout"))

    def test_the_sign_in_check_comes_before_the_first_fetch_task_in_the_snippet_text(self):
        text = cd.render_snippet(False, {}, [], [])
        gate = text.index("reason: 'signed out'")
        self.assertLess(text.index("isFullCourseAccess"), gate)
        first_call = min(text.index(call) for call in ("await fetchTask(", "await taskList(", "await taskRecord(", "await mainLine("))
        self.assertLess(gate, first_call)
        self.assertIn("const ALL_COURSES = [...COURSES, ...MATE_LESSONS.keys()]", text)
        self.assertLess(text.index("for (const course of ALL_COURSES)"), gate)
        self.assertLess(text.index("if ((await coursePage(course)).access === false)"), gate)


class Signature(unittest.TestCase):
    def test_report_health_requires_source_by_keyword(self):
        source = inspect.signature(cd.report_health).parameters["source"]
        self.assertIs(source.kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(source.default, inspect.Parameter.empty)

    def test_track_ck_takes_credits_only_by_keyword(self):
        # M009: credits is keyword-only, so a sixth positional argument is rejected.
        self.assertIs(inspect.signature(cd.track_ck).parameters["credits"].kind, inspect.Parameter.KEYWORD_ONLY)


class ChessKingLogTest(unittest.TestCase):
    def test_defense_range_keeps_a_previously_solved_position_among_new_solves(self):
        result, reason = cd.load_ck_result(os.path.join(FIXTURES, "test_ck_defense_range.json"), DAY, ZONE)
        self.assertIsNone(reason)
        positions = cd.tasks_by_position(result)[98, 57]
        fresh = {cd.task_key(s["course"], s["id"]) for s in result["new"]}
        row = item("round", "Chess King: Defense Level 3 #91~100")
        ops = {}
        verdict = cd.settle_range(row, (3, 91, 100), positions, result["lessonStats"]["98/57"], fresh, ops, None, CONFIG)
        self.assertEqual(verdict, "partial")
        self.assertEqual(ops["round"]["newName"], "Chess King: Defense Level 3 5 left (#91~100)")
        self.assertIn("5/10 solved", ops["round"]["body"])
        self.assertEqual(positions[99]["id"], 970099)


    def test_attempts_cover_fresh_and_hand_folded_solves_once(self):
        # Both solves are new to the log, but only the solve missing from the hand-updated snapshot goes to the round.
        snapshot = {"at": "x", "lessons": {"98/57": {"970301": 1, "970302": 0.5}}}
        tracker = {"seen": {"98/57": [970301]}, "attempts": []}
        task = {"fen": MADE_UP_FEN, "line": ["Rd8#"], "refutations": [[0, -520, ["h3", "Qxd1+"]]]}
        result = ck_result([solve(970302, 0.5, ["Rd8#"], task), solve(970303, 1)], {"98/57": "Topic C › Level 3"})
        credits = {}
        mixed = item("mixed", "Chess King: Mixed defense 1 tasks", notes="Difficulty 30~40")
        lines, _ = cd.check_chess_king(PLAN, result, snapshot, [mixed], {}, TODAY, CONFIG, extras=None, credits=credits)
        self.assertIn("1 new solve(s)", lines[0])
        misses = []
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cd.track_ck(result, tracker, misses, snapshot, DAY, credits=credits, config=CONFIG), ["ck-log: 2 attempt(s) logged, 1 miss(es) saved"])
        self.assertEqual(
            tracker["attempts"],
            [
                {"day": "2026-12-01", "course": 98, "lesson": 57, "theme": "Topic C › Level 3", "task_id": 970302, "progress": 0.5,
                 "band": None, "at": result["at"], "points": None, "item_id": None},
                {"day": "2026-12-01", "course": 98, "lesson": 57, "theme": "Topic C › Level 3", "task_id": 970303, "progress": 1,
                 "band": [30, 40], "at": result["at"], "points": None, "item_id": "mixed"},
            ],
        )
        self.assertEqual(tracker["seen"], {"98/57": [970301, 970302, 970303]})
        self.assertEqual(
            misses,
            [
                {
                    "id": "ck-98-970302",
                    "course": 98,
                    "lesson": 57,
                    "task_id": 970302,
                    "theme": "Topic C › Level 3",
                    "day": "2026-12-01",
                    "progress": 0.5,
                    "fen": MADE_UP_FEN,
                    "line": ["Rd8#"],
                    "refutations": [{"ply": 0, "eval": -520, "moves": ["h3", "Qxd1+"]}],
                }
            ],
        )
        self.assertEqual(cd.track_ck(result, tracker, misses, snapshot, DAY, credits=credits, config=CONFIG), ["ck-log: 0 attempt(s) logged, 0 miss(es) saved"])
        self.assertEqual(len(tracker["attempts"]), 2)
        self.assertEqual(len(misses), 1)

    def test_track_ck_deduplicates_by_course_task_and_day(self):
        # A readout repeats a task ID across two courses and overlaps an older log without timestamps.
        old = {"day": str(DAY), "course": 98, "lesson": 57, "theme": None, "task_id": 11, "progress": 0.5}
        yesterday = dict(old, day="2026-11-30", course=24, lesson=95)
        tracker = {"seen": {}, "attempts": [old.copy(), yesterday.copy()]}
        snapshot = {"lessons": {"98/57": {"11": 1}, "24/95": {"11": 1}}}
        result = ck_result([solve(11, 1), dict(solve(11, 1, course=24, lesson=95), points=0)])
        self.assertEqual(cd.track_ck(result, tracker, [], snapshot, DAY, credits={}, config=CONFIG), ["ck-log: 1 attempt(s) logged, 0 miss(es) saved"])
        self.assertEqual(tracker["attempts"], [
            old, yesterday,
            {"day": str(DAY), "course": 24, "lesson": 95, "theme": None, "task_id": 11, "progress": 1,
             "band": None, "at": result["at"], "points": 0, "item_id": None},
        ])

    def test_track_ck_requires_keyword_only_credits_and_config(self):
        args = (ck_result([solve(11, 1)]), {"seen": {}, "attempts": []}, [], {"lessons": {}}, DAY)
        with self.assertRaises(TypeError):
            cd.track_ck(*args, config=CONFIG)
        with self.assertRaises(TypeError):
            cd.track_ck(*args, {}, config=CONFIG)
        with self.assertRaises(TypeError):
            cd.track_ck(*args, credits={})
        with self.assertRaises(TypeError):
            cd.track_ck(*args, CONFIG, credits={})

    def test_defense_range_is_settled_once_when_its_prefix_also_matches_count_rounds(self):
        markers = dict(PLAN["markers"], ck_mixed=["Chess King: Defense", "Chess King: Mixed defense"])
        config = cd.settings(dict(PLAN, markers=markers))
        level = item("level", "Chess King: Defense Level 3 #7", slot=1)
        mixed = item("mixed", "Chess King: Mixed defense 1 tasks", notes="Difficulty 30~40", slot=2)
        attack = item("attack", "Chess King: Attack 1 tasks", notes="Difficulty 50~70", slot=3)
        self.assertEqual(cd.count_pool(level["title"], config), "defense")
        result = ck_result([solve(11, 1), solve(12, 0.8), solve(13, 1, course=24)])
        result["ranges"] = [{"course": 98, "lesson": 57, "tasks": [[7, 11, True, 1, None]]}]
        credits = {}
        with mock.patch.object(cd, "plan_update", wraps=cd.plan_update) as update:
            cd.check_chess_king(PLAN, result, {"lessons": {}}, [level, mixed, attack], {}, TODAY, config,
                                extras=None, credits=credits)
        self.assertEqual(credits, {"98/11": (level, None), "98/12": (mixed, (30, 40)), "24/13": (attack, (50, 70))})
        self.assertEqual([call.args[1]["id"] for call in update.call_args_list], ["level", "attack", "mixed"])

    def test_check_chess_king_requires_keyword_only_extras_and_credits(self):
        # Settling rounds requires the caller to specify both extras and credits by keyword.
        args = (PLAN, ck_result([]), {"lessons": {}}, [], {}, TODAY, CONFIG)
        for kwargs in ({}, {"extras": None}, {"credits": {}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(TypeError):
                cd.check_chess_king(*args, **kwargs)
        with self.assertRaises(TypeError):
            cd.check_chess_king(*args, [], {})

    def test_weekly_accuracy_by_iso_week_and_theme(self):
        attempts = [
            {"day": "2026-11-30", "course": 98, "lesson": 57, "theme": "Topic C › Level 3", "task_id": 1, "progress": 1},
            {"day": "2026-12-06", "course": 98, "lesson": 57, "theme": "Topic C › Level 3", "task_id": 2, "progress": 0.5},
            {"day": "2026-12-01", "course": 24, "lesson": 95, "theme": None, "task_id": 3, "progress": 0.8},
            {"day": "2026-12-07", "course": 98, "lesson": 57, "theme": "Topic C › Level 3", "task_id": 4, "progress": 1},
        ]
        self.assertEqual(
            cd.ck_weekly(attempts),
            {
                "2026-W49": {
                    "24/95": {"solved": 1, "perfect": 0, "mean_progress": 0.8},
                    "Topic C › Level 3": {"solved": 2, "perfect": 1, "mean_progress": 0.75},
                },
                "2026-W50": {"Topic C › Level 3": {"solved": 1, "perfect": 1, "mean_progress": 1.0}},
            },
        )

    def test_pending_misses_are_snapshot_solves_below_the_deck_score_not_saved_yet(self):
        snapshot = {"lessons": {"98/57": {"970302": 0.5, "970301": 1, "970310": 0.69}, "24/95": {"970203": 0.7, "970204": 0.2}}}
        saved = [{"id": "ck-98-970302"}]
        self.assertEqual(cd.pending_misses(snapshot, saved), [[24, 95, 970204], [98, 57, 970310]])

    def test_backfill_import_adds_each_miss_once(self):
        result = {
            "ok": True,
            "misses": [
                {"course": 98, "lesson": 57, "id": 970302, "task": {"fen": MADE_UP_FEN, "line": ["Rd8#"], "refutations": []}},
                {"course": 98, "lesson": 57, "id": 970310, "task": {"fen": MADE_UP_FEN, "line": ["Kf1"], "refutations": []}},
            ],
            "failed": [],
            "themes": {"98/57": "Topic C › Level 3"},
        }
        snapshot = {"lessons": {"98/57": {"970302": 0.5, "970310": 0.3}}}
        attempts = [{"day": "2026-12-01", "course": 98, "lesson": 57, "theme": None, "task_id": 970310, "progress": 0.3}]
        misses = [{"id": "ck-98-970302"}]
        self.assertEqual(cd.merge_misses(result, snapshot, attempts, misses), 1)
        self.assertEqual(misses[1]["id"], "ck-98-970310")
        # The day comes from the attempts log when the solve is in it, the score from the snapshot.
        self.assertEqual((misses[1]["day"], misses[1]["progress"], misses[1]["theme"]), ("2026-12-01", 0.3, "Topic C › Level 3"))
        self.assertEqual(cd.merge_misses(result, snapshot, attempts, misses), 0)

    def test_prepare_reports_from_the_last_close_and_backfills_in_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: os.path.join(tmp, name) for name in ("plan.json", "snap.json", "attempts.json", "misses.json", "s.js", "m.js")}
            cd.save_json(paths["plan.json"], PLAN)
            cd.save_json(paths["snap.json"], {"at": "x", "lessons": {"98/57": {"970301": 1, "970302": 0.5, "970310": 0.3}}})
            patches = {
                "PLAN_PATH": paths["plan.json"],
                "CK_SNAPSHOT_PATH": paths["snap.json"],
                "CK_ATTEMPTS_PATH": paths["attempts.json"],
                "CK_MISSES_PATH": paths["misses.json"],
                "CK_SNIPPET_PATH": paths["s.js"],
                "CK_MISSES_SNIPPET_PATH": paths["m.js"],
                "load_items": lambda lists: [],
            }
            with contextlib.ExitStack() as stack:
                for name, value in patches.items():
                    stack.enter_context(mock.patch.object(cd, name, value))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                close_args = argparse.Namespace(full=False, misses=False, limit=25)
                cd.prepare(close_args)
                with open(paths["s.js"], encoding="utf-8") as f:
                    self.assertIn('const KNOWN = {"98/57": [970301, 970302, 970310]};', f.read())
                # Once the attempts log exists, KNOWN is what the last close saw, so solves folded in by hand
                # since then are read again (and still kept out of rounds by the snapshot).
                cd.save_json(paths["attempts.json"], {"seen": {"98/57": [970301]}, "attempts": []})
                cd.prepare(close_args)
                with open(paths["s.js"], encoding="utf-8") as f:
                    snippet = f.read()
                self.assertIn('const KNOWN = {"98/57": [970301]};', snippet)
                self.assertIn("const MISSES = [];", snippet)
                self.assertIn("const DECK_SCORE = 0.7;", snippet)
                cd.prepare(argparse.Namespace(full=False, misses=True, limit=1))
                with open(paths["m.js"], encoding="utf-8") as f:
                    self.assertIn("const MISSES = [[98, 57, 970302]];", f.read())


class CKDeckTest(BoardTestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.puzzles = Path(tmp.name) / "puzzles"
        self.puzzles.mkdir()
        self.deck = self.puzzles / "external.jsonl"
        self.source = str(Path(tmp.name) / "ck_misses.json")
        paths = mock.patch.multiple(cd, CK_MISSES_PATH=self.source, EXTERNAL_CARDS_PATH=str(self.deck))
        paths.start()
        self.addCleanup(paths.stop)
        self.misses = [
            {"id": "ck-98-401", "fen": MADE_UP_FEN, "line": ["Rd8#"], "day": None, "progress": 0},
            {"id": "ck-98-402", "fen": "6k1/8/8/8/8/8/8/R5K1 w - - 0 1", "line": ["Ra8+", "Kf7", "Ra7+"],
             "day": "2026-12-01", "progress": 0.5, "theme": "Topic C › Level 3"},
            {"id": "ck-98-403", "fen": "7k/8/8/8/8/8/6K1/r7 b - - 0 1", "line": ["Ra2+"],
             "day": "2026-12-01", "progress": 0.25, "theme": "Topic B"},
        ]

    def test_ordered_jsonl_is_byte_identical_on_rerun(self):
        cd.save_json(self.source, self.misses)
        records = [{"id": f"external:{miss['id']}"} for miss in self.misses]
        self.board.put("deck", records + [{"id": "external:other-1"}, {"id": "mis-1"}], {})
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 3 written (3 new), 3 on the board")
        expected = (
            '{"id": "ck-98-403", "label": "Chess King · Topic B", "moves": ["Ra2+"], "solve_fen": "7k/8/8/8/8/8/6K1/r7 b - - 0 1"}\n'
            '{"id": "ck-98-402", "label": "Chess King · Topic C › Level 3", "moves": ["Ra8+", "Kf7", "Ra7+"], '
            '"solve_fen": "6k1/8/8/8/8/8/8/R5K1 w - - 0 1"}\n'
            '{"id": "ck-98-401", "label": "Chess King", "moves": ["Rd8#"], "solve_fen": "6k1/5ppp/8/8/8/1q6/5PPP/3R2K1 w - - 0 30"}\n'
        )
        self.assertEqual(self.deck.read_bytes(), expected.encode("utf-8"))
        os.utime(self.deck, (100, 100))
        mtime = self.deck.stat().st_mtime_ns
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 3 unchanged, 3 on the board")
        self.assertEqual(self.deck.stat().st_mtime_ns, mtime)
        self.assertEqual(list(self.puzzles.iterdir()), [self.deck])
        self.assertEqual(self.board.calls, ["deck", "deck"])

    def test_sort_ties_skips_and_changed_card_ids(self):
        latest = dict(self.misses[0], day="2026-12-02", progress=None)
        tied = dict(self.misses[2], id="ck-98-400")
        bad = [dict(latest, id="ck-98-404", fen=None), dict(latest, id="ck-98-405", line=[])]
        cd.save_json(self.source, [*self.misses[1:], latest, tied, *bad])
        self.deck.write_text('{"id": "ck-98-401", "label": "Old label"}\n', encoding="utf-8")
        self.board.put("deck", [{"id": "external:ck-98-401"}, {"id": "external:ck-98-402"}], {})
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 4 written (3 new), 2 skipped, "
                         "2 missing on the board: external:ck-98-400 · external:ck-98-403")
        ids = [json.loads(line)["id"] for line in self.deck.read_bytes().splitlines()]
        self.assertEqual(ids, ["ck-98-401", "ck-98-400", "ck-98-403", "ck-98-402"])

    def test_missing_misses_leave_the_old_deck_alone(self):
        self.deck.write_bytes(b"old deck\n")
        self.assertEqual(cd.write_ck_deck(), "ck-deck: skipped (ck_misses.json missing)")
        self.assertEqual(self.deck.read_bytes(), b"old deck\n")
        self.assertEqual(list(self.puzzles.iterdir()), [self.deck])
        self.assertEqual(self.board.calls, [])

    def test_missing_board_folder_is_left_absent(self):
        cd.save_json(self.source, self.misses)
        self.puzzles.rmdir()
        self.assertEqual(cd.write_ck_deck(), "ck-deck: skipped (board puzzles folder missing)")
        self.assertFalse(self.puzzles.exists())
        self.assertEqual(self.board.calls, [])

    def test_no_matching_board_records_lists_only_three_missing_ids(self):
        misses = [dict(self.misses[0], id=f"ck-98-{n}") for n in range(5)]
        cd.save_json(self.source, misses)
        records = [{"id": "external:ck-98-stale"}, {"id": "ck-98-0"}]
        self.board.put("deck", records, {"external:ck-98-0": {"history": []}})
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 5 written (5 new), 5 missing on the board: "
                         "external:ck-98-0 · external:ck-98-1 · external:ck-98-2 +2 more")

    def test_board_failure_keeps_the_new_deck_and_rerun_rechecks_it(self):
        cd.save_json(self.source, self.misses[:1])
        self.board.failures["deck"] = ValueError("made-up failure")
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 1 written (1 new), board check unavailable (made-up failure)")
        self.assertEqual(json.loads(self.deck.read_bytes())["id"], "ck-98-401")
        self.board.failures.clear()
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 1 unchanged, 1 missing on the board: external:ck-98-401")

    def test_failed_replace_preserves_the_old_file(self):
        cd.save_json(self.source, self.misses)
        old = b'{"id": "ck-98-401"}\n'
        self.deck.write_bytes(old)
        with mock.patch.object(cd.os, "replace", side_effect=OSError("made-up write failure")):
            with self.assertRaisesRegex(OSError, "made-up write failure"):
                cd.write_ck_deck()
        self.assertEqual(self.deck.read_bytes(), old)
        self.assertEqual(self.board.calls, [])

    def test_changed_write_overwrites_a_stale_temporary_file(self):
        miss = self.misses[0]
        cd.save_json(self.source, [miss])
        self.deck.write_bytes(b'{"id": "old"}\n')
        tmp = self.puzzles / "external.jsonl.tmp"
        tmp.write_bytes(b"partial card\n" * 100)
        self.board.put("deck", [{"id": "external:ck-98-401"}], {})
        self.assertEqual(cd.write_ck_deck(), "ck-deck: 1 written (1 new), 1 on the board")
        self.assertEqual(json.loads(self.deck.read_bytes()), cd.external_card(miss))
        self.assertFalse(tmp.exists())

    def test_ck_deck_command_prints_a_write_failure(self):
        cd.save_json(self.source, self.misses)
        with mock.patch.object(cd.os, "replace", side_effect=OSError("made-up write failure")):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                cd.COMMANDS["ck-deck"](argparse.Namespace(dry_run=False))
        self.assertEqual(output.getvalue(), "ck-deck: failed (made-up write failure)\n")

    def test_ck_deck_dry_run_counts_new_ids_and_leaves_the_file_alone(self):
        cd.save_json(self.source, self.misses)
        old = b'{"id": "ck-98-401"}\n'
        self.deck.write_bytes(old)
        with mock.patch.object(sys, "argv", ["close_day.py", "ck-deck", "--dry-run"]), contextlib.redirect_stdout(io.StringIO()) as output:
            args = cd.parse_args()
            cd.COMMANDS[args.command](args)
        self.assertEqual(output.getvalue(), "ck-deck: would write 3 cards (2 new)\n")
        self.assertEqual(self.deck.read_bytes(), old)
        self.assertEqual(list(self.puzzles.iterdir()), [self.deck])
        self.assertEqual(self.board.calls, [])


class PlannedRounds:
    # 12/3: 30 king-defender (chapter 90) solves came in while discovered-check rounds (chapter 80) were open.
    # A planned round's chapter comes from the weekly plan files, found by the round's header in the item's notes,
    # and the round takes only solves of that chapter. A generic "Attack 10 tasks" takes any attack chapter.
    WEEK = "[Why this round · week of 12/7 · {}]"
    DC = "Chess King: Attack 10 tasks (discovered check 30~40)"
    ALL = "Chess King: Attack ECT 2 10 tasks (all topics 50~70)"
    ALL_INSTRUCTION = (
        "Elementary Chess Tactics 2 → Test → tick all chapters → New → Difficulty 50~70 → 10 tasks. "
        "Before moving, list every check, capture and threat. For a capture, count the attackers again. Mark the round complete when you finish."
    )

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        rounds = [
            {"marker": self.WEEK.format("1/12"), "chapter": 80, "type": "attack"},
            {"marker": self.WEEK.format("2/12"), "chapter": None, "type": "mixed"},
            {"marker": self.WEEK.format("4/12"), "chapter": 90, "type": "attack"},
        ]
        topups = [{"marker": self.WEEK.format("top-up 1"), "chapter": 80}, {"marker": self.WEEK.format("top-up 7"), "chapter": 90}]
        cd.save_json(os.path.join(self.tmp, "2026-12-07.json"), {"rounds": rounds})
        cd.save_json(os.path.join(self.tmp, "2026-12-07.topups.json"), {"topups": topups})
        patcher = mock.patch.object(cd, "PLANS_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def attack(self, item_id, title, days, marker=None):
        notes = "Elementary Chess Tactics 1 → Test → …" + (f"\n\n{self.WEEK.format(marker)}\nwhy" if marker else "")
        return item(item_id, title, day=TODAY + datetime.timedelta(days=days), notes=notes)

    @staticmethod
    def solves(chapter, n, first=1):
        return [{"course": 24, "lesson": 900 + k, "chapter": chapter, "id": first + k, "progress": 1.0, "line": []} for k in range(n)]

    def close(self, items, solves):
        ops = {}
        self.credits = {}
        with contextlib.redirect_stdout(io.StringIO()):
            lines, ahead = cd.check_chess_king(PLAN, ck_result(solves), {"at": "x", "lessons": {}}, items, ops, TODAY, CONFIG,
                                              extras=None, credits=self.credits)
        return ops, lines, ahead


class AttackChapterTest(PlannedRounds, unittest.TestCase):
    def test_course_26_and_old_attack_never_exchange_solves(self):
        for reverse in (False, True):
            new = item("ect", self.ALL, notes=self.ALL_INSTRUCTION, slot=int(reverse))
            old = item("old", "Chess King: Attack 10 tasks", notes="Difficulty 30~40", slot=int(not reverse))
            placeholder = item("empty", "Chess King 10 tasks ①", slot=2)
            self.assertEqual(cd.count_pool(placeholder["title"], CONFIG), "any")
            ect = [dict(s, course=26) for s in self.solves(69, 12)]
            other = self.solves(69, 10)
            self.close([new, old, placeholder], (ect + other) if reverse else (other + ect))
            self.assertFalse(placeholder["completed"])
            self.assertEqual(self.credits, {f"{c}/{i}": pair for c, pair in [(24, (old, (30, 40))), (26, (new, (50, 70)))]
                                           for i in range(1, 11)})
            self.assertTrue(new["completed"] and old["completed"])

    def test_all_topics_instruction_wins_over_a_stale_saved_chapter(self):
        chapters = cd.planned_chapters(self.tmp)
        for marker in ("1/12", "top-up 7"):
            with self.subTest(marker=marker):
                notes = self.ALL_INSTRUCTION + "\n\n" + self.WEEK.format(marker)
                self.assertIsNone(cd.round_chapter(item("all", self.ALL, notes=notes), chapters, {}, CONFIG))

    def test_partial_all_topics_round_keeps_its_identity_after_the_close_renames_it(self):
        attack = item("all", self.ALL, notes=self.ALL_INSTRUCTION)
        self.close([attack], [dict(s, course=26) for s in self.solves(1, 7)])
        self.assertEqual(attack["title"], "Chess King: Attack ECT 2 3 tasks (left)")
        self.assertEqual(cd.round_size(attack["title"], CONFIG), 3)
        self.assertEqual(cd.round_band(attack["notes"], CONFIG), (50, 70))
        next_item = item("next", "Chess King: Next round", TODAY)
        cd.shift_streams(PLAN, {}, [attack, next_item], {}, [], TODAY, {"openings": [], "partial": 0}, CONFIG)
        self.assertEqual(next_item["title"], "Chess King: Attack ECT 2 3 tasks (left)")
        self.assertTrue(cd.is_all_attack(next_item, CONFIG))
        self.assertTrue(cd.is_all_attack(attack, CONFIG))
        self.assertIsNone(cd.round_chapter(attack, {}, {}, CONFIG))

    def test_all_topics_requires_an_explicit_attack_instruction(self):
        generic = "Chess King: Attack 10 tasks"
        for title, notes in (
            (generic, "Practice any attack chapter."),
            (generic, "Elementary Chess Tactics 1 → Test → Chapter 3~6 → New → Difficulty 40~60"),
            (self.ALL, "Chapter 4 discovered check only"),
            ("Chess King: Mixed defense 10 tasks", self.ALL_INSTRUCTION),
        ):
            with self.subTest(title=title, notes=notes):
                self.assertFalse(cd.is_all_attack(item("x", title, notes=notes), CONFIG))

    def test_all_topics_mentions_in_later_notes_are_ignored(self):
        for marker in (self.WEEK.format("1/12"), self.WEEK.format("top-up 1"), "[Progress · 12/1]",
                       "[Solved ahead · 12/1]", "[Result · 12/1]", "Other notes"):
            with self.subTest(marker=marker):
                notes = f"Chapter 4 discovered check only\n\n{marker}\n{self.ALL_INSTRUCTION}"
                self.assertFalse(cd.is_all_attack(item("dc", self.DC, notes=notes), CONFIG))

    def test_king_defender_solves_settle_the_king_defender_rounds_and_leave_discovered_check_open(self):
        items = [
            self.attack("dc1", self.DC, 1, "1/12"),
            self.attack("dc2", self.DC, 2, "top-up 1"),
            self.attack("kd1", "Chess King: Attack 10 tasks (king defenders 60~80)", 3, "4/12"),
            self.attack("kd2", "Chess King: Attack 10 tasks (king defenders 70~90)", 7, "top-up 7"),
        ]
        ops, lines, ahead = self.close(items, self.solves(90, 30))
        self.assertEqual(sorted(ops), ["kd1", "kd2"])
        self.assertTrue(all(ops[key]["completed"] for key in ("kd1", "kd2")))
        self.assertEqual(ahead["openings"], [TODAY + datetime.timedelta(days=3), TODAY + datetime.timedelta(days=7)])
        self.assertIn("ck: 10 new solve(s) had no item", lines)

    def test_a_generic_attack_round_takes_any_attack_chapter(self):
        ops, lines, _ = self.close([self.attack("any", "Chess King: Attack 10 tasks", 1)], self.solves(51, 10))
        self.assertTrue(ops["any"]["completed"])
        self.assertNotIn("ck: 10 new solve(s) had no item", lines)

    def test_a_partly_solved_round_keeps_its_chapter_through_the_rename(self):
        left = self.attack("left", "Chess King: Attack 3 tasks (left)", 2, "top-up 1")
        ops, lines, _ = self.close([left], self.solves(90, 3) + self.solves(80, 3, first=100))
        self.assertTrue(ops["left"]["completed"])
        self.assertIn("ck: 3 new solve(s) had no item", lines)

    def test_without_the_plan_files_a_planned_round_falls_back_to_any_attack_chapter(self):
        with mock.patch.object(cd, "PLANS_DIR", os.path.join(self.tmp, "missing")):
            ops, _, _ = self.close([self.attack("dc1", self.DC, 1, "1/12")], self.solves(90, 10))
        self.assertTrue(ops["dc1"]["completed"])

    def test_the_plan_files_map_each_header_to_its_chapter(self):
        chapters = cd.planned_chapters(self.tmp)
        self.assertEqual(
            chapters,
            {self.WEEK.format("1/12"): 80, self.WEEK.format("4/12"): 90, self.WEEK.format("top-up 1"): 80, self.WEEK.format("top-up 7"): 90},
        )
        self.assertIsNone(cd.round_chapter(self.attack("x", self.DC, 1, "11/12"), chapters, {}, CONFIG))
        self.assertEqual(cd.round_chapter(self.attack("y", self.DC, 1, "top-up 7"), chapters, {}, CONFIG), 90)

    def test_chapter_lookups_skip_empty_files_and_json_lists(self):
        marker = self.WEEK.format("1/12")
        chapter = {"short": "discovered check"}
        plan = {"rounds": [{"marker": marker, "chapter": 80}], "chapters": {"80": chapter}}
        with tempfile.TemporaryDirectory() as folder:
            cd.save_json(os.path.join(folder, "plan.json"), plan)
            (Path(folder) / "notes.json").touch()
            cd.save_json(os.path.join(folder, "list.json"), [])
            self.assertEqual(cd.plan_files(folder), [plan])
            self.assertEqual(cd.planned_chapters(folder), {marker: 80})
            self.assertEqual(cd.chapter_names(folder), {80: chapter})


class HandChangedAttackTest(PlannedRounds, unittest.TestCase):
    DOUBLE_CHECK = "Elementary Chess Tactics 1 → Test → Chapter 3 double check only → New → Difficulty {low}~{high} → {n} tasks."
    DISCOVERED_CHECK = "Elementary Chess Tactics 1 → Test → Chapter 4 discovered check only → New → Difficulty {low}~{high} → {n} tasks."

    def setUp(self):
        super().setUp()
        chapters = {
            "69": {"instruction": self.DOUBLE_CHECK},
            "80": {"instruction": self.DISCOVERED_CHECK},
        }
        cd.save_json(os.path.join(self.tmp, "2026-11-30.json"), {"chapters": chapters})
        solves = self.solves(80, 1, first=401) + self.solves(69, 1, first=302)
        self.readout = [dict(s, progress=0.75) for s in solves]

    def credited(self, instruction, override=True, block=""):
        notes = [instruction.format(n=10, low=40, high=50), self.WEEK.format("top-up 1")]
        if override:
            notes.append("[Changed by hand · 12/1] Practice double checks.")
        if block:
            notes.append(block)
        attack = item("attack", "Chess King: Attack 10 tasks (double check 40~50)", notes="\n\n".join(notes))
        ops, _, _ = self.close([attack], self.readout)
        return ops["attack"]["body"].splitlines()[-1]

    def test_override_credits_only_the_chapter_in_the_instruction(self):
        self.assertEqual(self.credited(self.DOUBLE_CHECK), "half right id 302 (0.75)")

    def test_without_an_override_only_the_topup_chapter_is_credited(self):
        self.assertEqual(self.credited(self.DOUBLE_CHECK, override=False), "half right id 401 (0.75)")

    def test_round_chapter_for_manual_planned_and_overridden_rounds(self):
        chapters = cd.planned_chapters(self.tmp)
        names = cd.chapter_names(self.tmp)
        double = self.DOUBLE_CHECK.format(n=10, low=40, high=50)
        discovered = self.DISCOVERED_CHECK.format(n=10, low=30, high=40)
        marker = self.WEEK.format("4/12")
        override = "[Changed by hand · 12/1] Use the instruction above."
        for notes, expected in (
            ([double, override], 69),
            ([double, marker], 90),
            ([discovered, marker, override], 80),
        ):
            with self.subTest(notes=notes):
                attack = item("attack", self.DC, notes="\n\n".join(notes))
                self.assertEqual(cd.round_chapter(attack, chapters, names, CONFIG), expected)

    def test_chapter_four_after_a_planner_marker_is_ignored(self):
        chapters = cd.planned_chapters(self.tmp)
        names = cd.chapter_names(self.tmp)
        instruction = "Practice any attack chapter."
        for marker in (self.WEEK.format("11/12"), self.WEEK.format("top-up 2"), "[Reason · 12/7 · top-up 2]"):
            with self.subTest(marker=marker):
                notes = f"{instruction}\n\n{marker}\nLast week you practised Chapter 4."
                attack = item("attack", self.DC, notes=notes)
                self.assertEqual(cd.instruction_text(notes, CONFIG).rstrip(), instruction)
                self.assertIsNone(cd.round_chapter(attack, chapters, names, CONFIG))

    def test_instruction_ends_at_the_first_block_or_planner_marker(self):
        instruction = "Open the course.\nPractise ten new tasks."
        self.assertEqual(cd.instruction_text(instruction, CONFIG), instruction)
        for first in ("[Result · 12/1]", "[Progress · 12/1]", "[Solved ahead · 12/1]", "[Reason · 12/7 · top-up 2]"):
            with self.subTest(first=first):
                notes = f"{instruction}\n\n{first}\nChapter 4\n\n{self.WEEK.format('1/12')}"
                self.assertEqual(cd.instruction_text(notes, CONFIG).rstrip(), instruction)

    def test_override_without_a_chapter_credits_both_solves(self):
        for marker in ("[Outcome · 12/1]", "[Progress · 12/1]", "[Solved ahead · 12/1]"):
            with self.subTest(marker=marker):
                credited = self.credited("Practice any attack chapter.", block=marker + "\nWorked on Chapter 3.")
                self.assertEqual(credited, "half right id 401 (0.75) · id 302 (0.75)")

    def test_override_with_a_range_or_multiple_chapters_credits_both_solves(self):
        for instruction in ("Chapter 3~6", "Ch. 4 and Chapter 3"):
            with self.subTest(instruction=instruction):
                self.assertEqual(self.credited(instruction), "half right id 401 (0.75) · id 302 (0.75)")

    def test_without_a_marker_or_override_only_the_instruction_chapter_is_credited(self):
        attack = item("attack", "Chess King: Attack 10 tasks", notes=self.DOUBLE_CHECK.format(n=10, low=40, high=50))
        ops, _, _ = self.close([attack], self.readout)
        self.assertEqual(ops["attack"]["body"].splitlines()[-1], "half right id 302 (0.75)")

    def test_same_day_rounds_each_take_the_solve_for_their_chapter(self):
        b_notes = self.DOUBLE_CHECK.format(n=10, low=40, high=50) + "\n\n[Changed by hand · 12/1] Practice double checks."
        a_notes = self.DISCOVERED_CHECK.format(n=10, low=30, high=40) + "\n\n" + self.WEEK.format("top-up 1")
        b = item("B", "Chess King: Attack 10 tasks (double check 40~50)", notes=b_notes, slot=0)
        a = item("A", self.DC, notes=a_notes, slot=1)
        ops, _, _ = self.close([b, a], self.readout)
        self.assertEqual(ops["A"]["body"].splitlines()[-1], "half right id 401 (0.75)")
        self.assertEqual(ops["B"]["body"].splitlines()[-1], "half right id 302 (0.75)")


class ExtraRoundTest(PlannedRounds, unittest.TestCase):
    # Solves no open round took become one completed extra round per attack chapter, titled and worded from the
    # planner's chapter table in the weekly plan files, like the hand-made 643C2AD6 of 12/2.
    TABLE = {
        "90": {
            "short": "king defenders",
            "title": "Chess King: Attack {n} tasks (king defenders {low}~{high})",
            "instruction": "Elementary Chess Tactics 1 → Test → Chapter 5 removing the king's defenders only → New → Difficulty {low}~{high} → {n} tasks.",
        }
    }

    def setUp(self):
        super().setUp()
        path = os.path.join(self.tmp, "2026-12-07.json")
        cd.save_json(path, dict(cd.load_json(path, None), chapters=self.TABLE))

    @staticmethod
    def pointed(chapter, n, first=1, points=60):
        return [dict(solve, points=points + k) for k, solve in enumerate(PlannedRounds.solves(chapter, n, first))]

    def plan_extras(self, items, solves):
        ops, extras = {}, []
        with contextlib.redirect_stdout(io.StringIO()):
            lines, _ = cd.check_chess_king(PLAN, ck_result(solves), {"at": "x", "lessons": {}}, items, ops, TODAY, CONFIG,
                                          extras=extras, credits={})
        return extras, lines

    def kd_rounds(self):
        return [
            self.attack("kd1", "Chess King: Attack 10 tasks (king defenders 60~80)", 3, "4/12"),
            self.attack("kd2", "Chess King: Attack 10 tasks (king defenders 70~90)", 7, "top-up 7"),
            self.attack("dc1", self.DC, 1, "1/12"),
        ]

    def test_hand_recipe_shares_credits_for_count_and_extra_rounds(self):
        # The hand recipe logs count and extra attempts before the proposed extra has a Reminders ID.
        result = ck_result(self.pointed(90, 4, points=68))
        snapshot = {"lessons": {}}
        tracker = {"seen": {}, "attempts": []}
        count = item("count", "Chess King: Attack 2 tasks", notes="Difficulty 40~50")
        extras, credits = [], {}
        with contextlib.redirect_stdout(io.StringIO()):
            cd.check_chess_king(PLAN, result, snapshot, [count], {}, TODAY, CONFIG, extras=extras, credits=credits)
        cd.track_ck(result, tracker, [], snapshot, DAY, credits=credits, config=CONFIG)
        self.assertEqual([row[1] for row in extras], ["Chess King: Attack 2 tasks (king defenders 70~80)"])
        self.assertEqual(tracker["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900 + k, "theme": None, "task_id": 1 + k, "progress": 1,
             "band": band, "at": result["at"], "points": 68 + k, "item_id": item_id}
            for k, (band, item_id) in enumerate([([40, 50], "count"), ([40, 50], "count"), ([70, 80], None), ([70, 80], None)])
        ])

    def test_leftover_solves_become_one_completed_extra_round_shaped_like_643C2AD6(self):
        solves = self.pointed(90, 30)
        extras, lines = self.plan_extras(self.kd_rounds(), solves)
        left = solves[20:]
        block = "\n".join(["[Result · 12/1 done]"] + cd.score_lines(cd.round_tasks(left), None, CONFIG))
        block += "\nclean tasks " + " · ".join(f"id {task['id']} (1.00)" for task in left)
        self.assertEqual(
            extras,
            [("2026-12-01", "Chess King: Attack 10 tasks (king defenders 80~90)",
              "Elementary Chess Tactics 1 → Test → Chapter 5 removing the king's defenders only → New → Difficulty 80~90 → 10 tasks.\n"
              "Extra round: solved on 12/1 beyond the plan.\n\n" + block, "Chess King")],
        )
        self.assertIn("ck: 1 extra round(s) for 10 solve(s) beyond the plan", lines)
        self.assertFalse([line for line in lines if "had no item" in line])

    def test_course_26_extra_precedes_the_course_24_chapter_extra(self):
        extras, _ = self.plan_extras([], self.solves(90, 1) + [solve(2, 1, course=26, lesson=3)])
        self.assertEqual([row[1] for row in extras],
                         ["Chess King: Attack ECT 2 1 tasks", "Chess King: Attack 1 tasks (king defenders)"])

    def test_without_points_the_extra_round_has_no_band_and_says_so(self):
        extras, _ = self.plan_extras([], self.solves(90, 4))
        ((date, title, notes, list_name),) = extras
        self.assertEqual((date, title, list_name), ("2026-12-01", "Chess King: Attack 4 tasks (king defenders)", "Chess King"))
        self.assertTrue(notes.startswith(
            "Extra round: solved on 12/1 beyond the plan. No difficulty band: the Chess King readout had no points for these tasks.\n\n[Result · 12/1 done]\n"
        ))

    def test_a_chapter_missing_from_the_table_keeps_the_had_no_item_line(self):
        extras, lines = self.plan_extras([], self.pointed(69, 5))
        self.assertEqual(extras, [])
        self.assertIn("ck: 5 new solve(s) had no item", lines)

    def test_an_extra_round_already_there_is_not_made_again(self):
        notes = (self.TABLE["90"]["instruction"].format(n=10, low=60, high=70)
                 + "\nExtra round: solved on 12/1 beyond the plan.\n\n[Result · 12/1 done]\n"
                 + "clean 10/10 · average score 1.00 (max 1.0)\nclean tasks "
                 + " · ".join(f"id {n} (1.00)" for n in range(1, 11)))
        made = item("made", "Chess King: Attack 10 tasks (king defenders 60~70)", completed=True, notes=notes)
        extras, lines = self.plan_extras([made], self.pointed(90, 10, points=61))
        self.assertEqual(extras, [])
        self.assertIn("ck: 0 extra round(s) for 0 solve(s) beyond the plan, 1 already there", lines)
        self.assertFalse([line for line in lines if "had no item" in line])

    def test_bands_follow_the_points_in_steps_of_ten(self):
        band = lambda *points: cd.solve_band([{"points": p} for p in points])
        self.assertEqual((band(63, 78), band(60, 60), band(80, 89.5), band(61, None), band()), ((60, 80), (60, 70), (80, 90), None, None))

    def test_extra_with_a_unicode_line_break_matches_the_notes_shown_by_reminders(self):
        solves = self.pointed(90, 1)
        names = {90: dict(self.TABLE["90"], instruction="First step\u2028Second step")}
        [(row, _)] = cd.extra_rounds(solves, names, [], DAY, "Chess King", CONFIG)
        shown = item("made", row[1], completed=True, notes=row[2].replace("\u2028", "\n"))
        self.assertEqual(cd.extra_rounds(solves, names, [shown], DAY, "Chess King", CONFIG), [(None, solves)])


class UnknownChessKingKindTest(unittest.TestCase):
    # 12/2: a mixed round was hand-changed into a trial "Opening blunders" round, a Chess King kind the
    # day-close has no pool or range for. It must pass through the close untouched and never be auto-checked.
    BLUNDERS = "Chess King: Opening blunders 10 tasks (Scandinavian #1~10)"

    def items(self):
        hand = "Chess Opening Blunders › Scandinavian defense → #1~10 in order, 10 tasks.\n\n[Changed by hand · 12/2] Trial round"
        return [
            item("trial", self.BLUNDERS, day=TODAY + datetime.timedelta(days=1), notes=hand),
            item("late", self.BLUNDERS, day=DAY, notes="Chess Opening Blunders › Petrov → #1~10 in order, 10 tasks."),
            item("ticked", self.BLUNDERS, day=DAY, completed=True, notes="checked by the coaching session"),
            item("mixed", "Chess King: Mixed defense 10 tasks (30~40)", day=TODAY + datetime.timedelta(days=1), notes="steps"),
        ]

    def test_the_close_neither_checks_nor_counts_it(self):
        items = self.items()
        self.assertIsNone(cd.count_pool(self.BLUNDERS, CONFIG))
        self.assertIsNone(cd.defense_range(items[0], CONFIG))
        self.assertFalse(cd.is_placeholder(self.BLUNDERS, CONFIG))
        ops = {}
        with contextlib.redirect_stdout(io.StringIO()):
            lines, ahead = cd.check_chess_king(PLAN, ck_result([solve(970306, 1)]), {"at": "x", "lessons": {}}, items, ops, TODAY,
                                              CONFIG, extras=None, credits={})
        # Only the mixed round takes the new solve (1 of 10 solved ahead); the trial items get no op.
        self.assertEqual(sorted(ops), ["mixed"])
        self.assertEqual(ops["mixed"]["newName"], "Chess King: Mixed defense 9 tasks (left)")
        self.assertIn("1 new solve(s)", lines[0])
        self.assertEqual(ahead, {"openings": [], "partial": 1})

    def test_the_shift_keeps_the_hand_changed_one_and_carries_the_unfinished_one(self):
        items = self.items()
        ops, additions, state = {}, [], {}
        with contextlib.redirect_stdout(io.StringIO()):
            cd.shift_streams(PLAN, state, items, ops, additions, TODAY, {"openings": [], "partial": 0}, CONFIG)
        self.assertNotIn("trial", ops)
        self.assertEqual(ops["late"], {"id": "late", "delete": True})
        self.assertEqual((ops["mixed"]["newName"], ops["mixed"]["body"]), (self.BLUNDERS, "Chess Opening Blunders › Petrov → #1~10 in order, 10 tasks.\n(moved from 12/1)"))
        self.assertEqual(state["carry"]["ck"], [{"name": "Chess King: Mixed defense 10 tasks (30~40)", "body": "steps"}])


class ExplainTest(unittest.TestCase):
    # The explainer is replaced by fixtures/explain_stub.py, so no test starts uv.
    def use(self, mode, timeout=20):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(cd, "EXPLAIN_COMMAND", (sys.executable, "-I", STUB, mode)))
        stack.enter_context(mock.patch.object(cd, "EXPLAIN_TIMEOUT", timeout))
        self.addCleanup(stack.close)

    def solves(self):
        task = {"fen": MADE_UP_FEN, "line": [], "refutations": []}
        return [
            solve(1, 0.3, ["Rd8#"], task),
            solve(2, 0.5, ["Qxh7+", "Kxh7", "Rh3+", "…"], task),
            # 0.65 is a half-right solve: its result line has no answer, so it is not sent.
            solve(3, 0.65, ["Nf5"], task),
            # The explainer rejects this one; it keeps the plain move names.
            solve(4, 0.2, ["Kh1"], dict(task, fen="bad")),
            # No FEN (a range position without a fresh solve): not sent.
            solve(5, 0.1, ["Kg2"]),
        ]

    def test_answers_take_the_explainer_text(self):
        self.use("ok")
        solves = self.solves()
        self.assertEqual(cd.explain_answers(solves), [])
        self.assertEqual(solves[0]["explained"], "You: explains Rd8#")
        self.assertEqual(solves[1]["explained"], "You: explains Qxh7+ → They: explains Kxh7 → You: explains Rh3+ → …")
        self.assertEqual([s.get("explained") for s in solves[2:]], [None, None, None])
        lines = cd.score_lines([dict(s) for s in solves], None, CONFIG)
        self.assertIn("missed id 1 (0.30) answer: You: explains Rd8#", lines)
        self.assertIn("missed id 4 (0.20) answer: King h1 (Kh1)", lines)

    def test_the_solver_is_the_side_to_move_in_the_task_fen(self):
        # A Chess King task is solved by the side to move, so a Black-to-move task's first move is "You:" too.
        self.use("ok")
        black = {"fen": "3r2k1/5ppp/8/8/8/1Q6/5PPP/6K1 b - - 0 30", "line": [], "refutations": []}
        solves = [solve(6, 0.3, ["Rd1+", "Qf1"], black), solve(7, 0.3, ["Rd8#"], {"fen": MADE_UP_FEN, "line": [], "refutations": []})]
        self.assertEqual(cd.explain_answers(solves), [])
        self.assertEqual([s["explained"] for s in solves], ["You: explains Rd1+ → They: explains Qf1", "You: explains Rd8#"])

    def test_count_round_notes_carry_the_explanation(self):
        self.use("ok")
        result = ck_result([solve(970302, 0.3, ["Rd8#"], {"fen": MADE_UP_FEN, "line": ["Rd8#"], "refutations": []})])
        cd.explain_answers(result["new"])
        ops = {}
        round_item = item("r", "Chess King: Mixed defense 10 tasks", notes="steps")
        with contextlib.redirect_stdout(io.StringIO()):
            cd.check_chess_king(PLAN, result, {"at": "x", "lessons": {}}, [round_item], ops, TODAY, CONFIG, extras=None, credits={})
        self.assertEqual(ops["r"]["newName"], "Chess King: Mixed defense 9 tasks (left)")
        self.assertIn("missed id 970302 (0.30) answer: You: explains Rd8#", ops["r"]["body"])

    def test_range_position_without_its_own_explanation_stays_plain(self):
        result = ck_result([solve(5, 0.5), dict(solve(5, 0.5, course=42, lesson=85), explained="Mate answer")])
        result["ranges"] = [{"course": 98, "lesson": 57, "tasks": [[1, 5, True, 0.5, None]]}]
        self.assertIsNone(cd.tasks_by_position(result)[98, 57][1]["explained"])

    def test_range_position_keeps_the_explanation_from_its_course(self):
        result = ck_result([dict(solve(5, 0.5, course=98, lesson=57), explained="Range answer"),
                            dict(solve(5, 0.5, course=42, lesson=85), explained="Mate answer")])
        result["ranges"] = [{"course": 98, "lesson": 57, "tasks": [[1, 5, True, 0.5, None]]}]
        self.assertEqual(cd.tasks_by_position(result)[98, 57][1]["explained"], "Range answer")

    def test_failing_explainer_keeps_plain_names(self):
        self.use("fail")
        solves = self.solves()
        self.assertEqual(
            cd.explain_answers(solves),
            ["ck: move explainer unavailable (error: stdin is not JSON: made-up failure), plain move names kept"],
        )
        self.assertFalse(any("explained" in s for s in solves))

    def test_slow_explainer_times_out(self):
        self.use("slow", timeout=1)
        report = cd.explain_answers(self.solves())
        self.assertTrue(report[0].startswith("ck: move explainer unavailable (Command"), report)

    def test_nothing_to_explain_starts_nothing(self):
        with mock.patch.object(cd, "EXPLAIN_COMMAND", ("/nonexistent/explainer",)):
            self.assertEqual(cd.explain_answers([solve(1, 1), solve(2, 0.3, ["Kg2"])]), [])


class StudyLogTest(unittest.TestCase):
    def study(self, item_id, title, day, completed=True, notes="https://www.youtube.com/watch?v=madeup01\nchannel · 6 min"):
        return item(item_id, title, day=day, completed=completed, notes=notes)

    def items(self):
        return [
            self.study("v1", "Video: made-up video 1", DAY - datetime.timedelta(days=1)),
            self.study("l1", "Lesson: made-up lesson 1", DAY, notes="https://www.chess.com/lessons/made-up\nabout"),
            item("c1", "Chess King: Defense Level 3 #1~10", completed=True, notes="steps\n\n[Result · 12/1 auto-checked]\nclean 9/10"),
            # Done ahead: it is dated by the day being closed.
            self.study("v2", "Video: watched early", DAY + datetime.timedelta(days=2)),
            self.study("v3", "Video: not watched", DAY, completed=False),
            item("g1", "Rapid game 1", completed=True),
            item("t1", "Threat quiz x10", completed=True),
            # Older than the lookback.
            self.study("v4", "Video: too old", DAY - datetime.timedelta(days=20)),
            # A legacy stream prefix still counts.
            self.study("v5", "Clip: old prefix", DAY),
        ]

    def test_a_tactic_or_not_item_is_neither_study_nor_carried_forward(self):
        # "Tactic or not?" must not be read as the "Tactics book" stream: no study entry, no carry-over.
        ticked = item("t", "Tactic or not? ×10", completed=True)
        unticked = item("o", "Tactic or not? ×10", day=DAY - datetime.timedelta(days=1))
        self.assertEqual((cd.stream_of(ticked, CONFIG), cd.stream_of(unticked, CONFIG)), (None, None))
        entries, state = [], {"carry": {}}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cd.log_study(CONFIG, [ticked], entries, DAY), ["study: nothing new"])
            self.assertEqual(cd.shift_streams(PLAN, state, [unticked], {}, [], DAY, None, CONFIG), ["shift: nothing to move"])
        self.assertEqual((entries, state), ([], {"carry": {}}))

    def test_a_paused_puzzle_item_is_not_study(self):
        paused = item("t", "Safety check x10", completed=True, notes="link\n\n[Paused · 12/1] moving to the Chess Coach Board")
        entries = []
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cd.log_study(CONFIG, [paused], entries, DAY), ["study: nothing new"])
        self.assertEqual(entries, [])

    def test_completed_study_items_are_logged_once(self):
        items = self.items()
        entries = []
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cd.log_study(CONFIG, items, entries, DAY), ["study: 5 new, 0 updated"])
            self.assertEqual(cd.log_study(CONFIG, items, entries, DAY), ["study: nothing new"])
        self.assertEqual(
            [(e["item_id"], e["day"], e["kind"], e["url"], e["principles"]) for e in entries],
            [
                ("v1", "2026-11-30", "commute_video", "https://www.youtube.com/watch?v=madeup01", []),
                ("c1", "2026-12-01", "ck", None, []),
                ("v5", "2026-12-01", "commute_video", "https://www.youtube.com/watch?v=madeup01", []),
                ("l1", "2026-12-01", "weekday_lesson", "https://www.chess.com/lessons/made-up", []),
                ("v2", "2026-12-01", "commute_video", "https://www.youtube.com/watch?v=madeup01", []),
            ],
        )

    def test_principles_written_later_refresh_the_entry_but_not_its_day(self):
        items = self.items()
        entries = []
        with contextlib.redirect_stdout(io.StringIO()):
            cd.log_study(CONFIG, items, entries, DAY)
            items[0]["notes"] += (
                "\n\n[Learned · 12/2]\n· check what the last move threatens\n\n· play only safe moves"
                "\n\n[Takeaways · 12/3]\n· an older block name\n\n[Result · 12/2]\ndone"
            )
            self.assertEqual(cd.log_study(CONFIG, items, entries, DAY + datetime.timedelta(days=1)), ["study: 0 new, 1 updated"])
        self.assertEqual(
            entries[0]["principles"],
            ["[Learned · 12/2]\n· check what the last move threatens\n\n· play only safe moves", "[Takeaways · 12/3]\n· an older block name"],
        )
        self.assertEqual(entries[0]["day"], "2026-11-30")

    def test_backfill_can_be_limited_to_days_and_kinds(self):
        entries = []
        with contextlib.redirect_stdout(io.StringIO()):
            cd.log_study(CONFIG, self.items(), entries, DAY, {DAY - datetime.timedelta(days=1)}, {"commute_video"})
        self.assertEqual([e["item_id"] for e in entries], ["v1"])


class HealthTest(unittest.TestCase):
    def test_weekly_steps_match_the_four_weekly_check_fixes(self):
        self.assertEqual(cd.WEEKLY_HEALTH_STEPS, {
            "Re-band did not settle", "Chess King attack pool", "Chess King mixed pool low", "Chess King defense used up",
        })

    def entries(self, name, since=None):
        path = os.path.join(FIXTURES, name)
        offset = 0
        if since:
            with open(path, "rb") as f:
                offset = f.read().index(since.encode())
        return cd.run_entries(path, offset)

    def test_simulated_failure_run_asks_for_one_warning_item(self):
        # fixtures/run_log_failure.log: a clean run on 12/1, then a late run on 12/2 at 09:12 with a failing
        # board call for Tactic or not?, a rapid game with no item and a Chess King readout timeout.
        entries = self.entries("run_log_failure.log", "2026-12-02 09:12")
        self.assertEqual(entries[0][1], "puzzles: scan unavailable (RuntimeError: made-up failure)")
        problems = cd.health_problems(entries, TODAY, CONFIG)
        self.assertEqual([p["step"] for p in problems], ["Late run", "Board puzzle answers", "Rapid game without an item", "Chess King readout"])
        change = cd.health_change(problems, [], TODAY, " 09:12", CONFIG)
        self.assertEqual(
            change,
            (
                "add",
                (
                    "2026-12-02",
                    "⚠️ Overnight close problem: Late run · Board puzzle answers · Rapid game without an item · Chess King readout",
                    "[Problem · 12/2 09:12]\n"
                    "· Late run: Ran 12/2 09:12; keep the Mac awake at 03:00\n"
                    "· Board puzzle answers: Tick yesterday's board puzzle items by hand if done; the board's scan answers "
                    "could not be read (RuntimeError: made-up failure)\n"
                    "· Rapid game without an item: Add an extra game item for 2026-12-01 and note its result: "
                    "https://www.chess.com/game/live/900000000003\n"
                    "· Chess King readout: Keep the Chess King tab visible, then rerun the overnight close "
                    "(snippet failed: fetchTask timeout 98/57/-1)",
                ),
            ),
        )

    def test_a_quiz_not_on_the_board_yet_is_no_problem_but_a_failing_one_is(self):
        # Until the board PRs bring them, deck, safety and threats answer "not on the board yet" every night.
        quiet = [(None, "puzzles: deck unavailable (not on the board yet)")]
        self.assertEqual(cd.health_problems(quiet, TODAY, CONFIG), [])
        failing = [(None, "puzzles: deck unavailable (Expecting value: line 1 column 1 (char 0))")]
        self.assertEqual(
            [(p["step"], p["fix"]) for p in cd.health_problems(failing, TODAY, CONFIG)],
            [("Board puzzle answers", "Tick yesterday's board puzzle items by hand if done; the board's deck answers could not be read "
              "(Expecting value: line 1 column 1 (char 0))")],
        )

    def test_clean_run_asks_for_nothing(self):
        entries = self.entries("run_log_clean.log")
        self.assertEqual(cd.health_problems(entries, TODAY, CONFIG), [])
        self.assertIsNone(cd.health_change([], [], TODAY, " 03:13", CONFIG))

    def test_course_order_warning_and_stream_move(self):
        _, _, _, lines = CourseOrderTest.holder_after_later_chapter()
        problems = cd.health_problems([(None, line) for line in lines], TODAY, CONFIG)
        self.assertEqual([(p["step"], p["fix"]) for p in problems], [(
            "Course order",
            "Put the chapters back in order by hand (Lesson: Course Y ch.1 on 12/12 after ch.2 on 12/7)",
        )])
        move = "shift: sat_lesson -> weekday_lesson for Lesson: Candidate Moves · 1. Checks (video), before ch.2 on 12/6"
        self.assertEqual(cd.health_problems([(None, move)], TODAY, CONFIG), [])

    def test_rerun_with_the_same_problems_is_idempotent(self):
        problems = cd.health_problems(self.entries("run_log_failure.log", "2026-12-02 09:12"), TODAY, CONFIG)
        _, (date, title, notes) = cd.health_change(problems, [], TODAY, " 09:12", CONFIG)
        warning = item("w", title, day=TODAY, notes=notes)
        self.assertEqual(cd.health_change(problems, [warning], TODAY, " 09:40", CONFIG), ("already", None))

    def test_new_problem_on_rerun_is_appended_to_the_same_item_and_reopens_it(self):
        problems = cd.health_problems(self.entries("run_log_failure.log", "2026-12-02 09:12"), TODAY, CONFIG)
        _, (date, title, notes) = cd.health_change(problems, [], TODAY, " 09:12", CONFIG)
        # The user already ticked the warning; a problem it did not list brings it back.
        warning = item("w", title, day=TODAY, notes=notes, completed=True)
        crash = cd.health_problems([(None, "close_day apply error: made-up crash")], TODAY, CONFIG)
        kind, op = cd.health_change(crash, [warning], TODAY, "", CONFIG)
        self.assertEqual(kind, "update")
        self.assertEqual(op["newName"], title + " · Close script error")
        self.assertEqual(op["body"], notes + "\n\n[Problem · 12/2]\n· Close script error: Check run.log (made-up crash)")
        self.assertIs(op["completed"], False)

    def test_a_warning_with_a_legacy_title_is_reused_and_renamed(self):
        crash = cd.health_problems([(None, "close_day apply error: made-up crash")], TODAY, CONFIG)
        warning = item("w", "⚠️ Old warning: Late run", day=TODAY, notes="[Problem · 12/2]\n· Late run: earlier")
        kind, op = cd.health_change(crash, [warning], TODAY, "", CONFIG)
        self.assertEqual((kind, op["newName"]), ("update", "⚠️ Overnight close problem: Late run · Close script error"))

    def test_rules_name_the_step(self):
        cases = {
            "ck: skipped (snippet failed: Sign-in page shown), Chess King items neither checked nor moved": "Chess King sign-in",
            "ck: skipped (snippet failed: browser pane hidden), Chess King items neither checked nor moved": "Chess King readout",
            "ck: skipped (result taken on 2026-12-01, not 2026-12-02), Chess King items neither checked nor moved": "Chess King readout",
            "ck: skipped (ck_snapshot.json missing), Chess King items neither checked nor moved": "Chess King snapshot",
            "games: skipped, Chess.com archive unavailable (<urlopen error timed out>)": "Chess.com games",
            "puzzles: scan unavailable (Expecting value: line 1 column 1 (char 0))": "Board puzzle answers",
            "puzzles: threats unavailable (not on the board yet)": None,
            "close_day apply error: made-up crash": "Close script error",
            "games: no unclosed day to check": None,
            "ck: 3 new solve(s) had no item": None,
            "ck: move explainer unavailable (exit 2), plain move names kept": None,
            "ck-deck: 2 written (1 new), 1 missing on the board: external:ck-98-1": "Chess King deck",
            "ck-deck: 2 unchanged, 3 skipped, 1 missing on the board: external:ck-98-1": "Chess King deck",
            "ck-deck: 2 unchanged, 2 on the board": None,
            "ck-deck: 2 written (2 new), board check unavailable (made-up failure)": None,
            "ck-deck: skipped (ck_misses.json missing)": None,
            "ck-deck: skipped (board puzzles folder missing)": None,
            "ck-deck: would write 2 cards (1 new)": None,
            "health: ok": None,
        }
        for message, step in cases.items():
            problems = cd.health_problems([(None, message)], TODAY, CONFIG)
            self.assertEqual([p["step"] for p in problems], [step] if step else [], message)
        login = cd.health_problems([(None, next(iter(cases)))], TODAY, CONFIG)[0]["fix"]
        self.assertEqual(login, "Sign in to learn.chessking.com in your browser, then rerun the overnight close")

    def test_signed_out_and_low_mixed_pool_name_their_steps(self):
        signed_out = "ck: skipped (snippet failed: signed out: isFullCourseAccess is false on course 98), Chess King items neither checked nor moved"
        problem = cd.health_problems([(None, signed_out)], TODAY, CONFIG)[0]
        self.assertEqual((problem["step"], problem["fix"]), ("Chess King signed out", "Sign in to Chess King in your browser, then rerun the overnight close"))
        low = cd.health_problems([(None, "mixed pool: 30~40 has 12 new tasks in the 12/3 readout (fewer than 20)")], TODAY, CONFIG)[0]
        self.assertEqual(low["step"], "Chess King mixed pool low")
        self.assertEqual(low["fix"], "The mixed-defense pool needs attention: 30~40 has 12 new tasks in the 12/3 readout (fewer than 20). "
                         "Mixed rounds fall back to the other topic or to All topics; choosing another source is a decision for the weekly check")
        _, (_, title, _) = cd.health_change([problem, low], [], TODAY, "", CONFIG)
        self.assertEqual(title, "⚠️ Overnight close problem: Chess King signed out · Chess King mixed pool low")
        self.assertEqual(cd.health_problems([(None, "ck-pool: New tasks by difficulty in 52 lesson(s): 30~40 25")], TODAY, CONFIG), [])

    def test_topic_missing_from_the_readout_reads_as_needing_attention(self):
        line = "mixed pool: Defending with another piece not in the readout"
        problem, = cd.health_problems([(None, line)], TODAY, CONFIG)
        self.assertEqual((problem["step"], problem["fix"]), (
            "Chess King mixed pool low",
            "The mixed-defense pool needs attention: Defending with another piece not in the readout. "
            "Mixed rounds fall back to the other topic or to All topics; choosing another source is a decision for the weekly check",
        ))

    def test_defense_used_up_reports_the_planners_round_count_and_weekly_check_fix(self):
        line = "defense: Defending From Mate is used up after Level 4; 3 defense round(s) became mixed defense"
        self.assertEqual(cd.health_problems([(None, line)], TODAY, CONFIG), [{
            "step": "Chess King defense used up",
            "fix": "Defending From Mate is used up after Level 4; 3 defense round(s) became mixed defense. "
                   "Defense slots take mixed defense rounds; choosing another defense source is a decision for the weekly check",
            "line": line,
        }])

    def test_pool_errors_and_round_decisions_reach_the_health_item(self):
        cases = [
            ("ck-pool: no New-task counts in the readout (pool count stopped after 25 s)",
             "Chess King mixed pool readout", "pool count stopped after 25 s"),
            ("ck-pool: no attack counts in the readout (fetchTask timeout 24/95/-1)",
             "Chess King attack pool readout", "fetchTask timeout 24/95/-1"),
            ("attack pool: discovered check is maxed at 30~40 (12/5 0.98); its rounds go to king defenders",
             "Chess King attack pool", None),
            ("attack pool: every tactics chapter is maxed or has no room; staying at discovered check 30~40 (8 new, 10 booked)",
             "Chess King attack pool", None),
            ("attack pool: king defenders has no band with room (12/5 readout); 2 round(s) left as they are",
             "Chess King attack pool", None),
            ("attack pool: no full counts for discovered check yet; its band follows the range only",
             "Chess King attack pool", None),
            ("mixed pool: 30~40 has 25 new tasks for 3 open round(s), 30 needed (12/5 readout)",
             "Chess King mixed pool low", None),
        ]
        for line, step, detail in cases:
            with self.subTest(line=line):
                problem, = cd.health_problems([(None, line)], TODAY, CONFIG)
                self.assertEqual((problem["step"], problem["line"]), (step, line))
                self.assertIn(detail or line.split(": ", 1)[1], problem["fix"])
        partial = "ck-pool: attack discovered check: 30~40 148 (17 lesson(s), 3 not counted yet)"
        self.assertEqual(cd.health_problems([(None, partial)], TODAY, CONFIG), [])

    def test_run_inside_the_window_is_not_late(self):
        stamp = datetime.datetime(2026, 12, 2, 4, 59)
        self.assertEqual(cd.health_problems([(stamp, "shift: nothing to move")], TODAY, CONFIG), [])
        self.assertEqual(cd.health_problems([(stamp.replace(hour=2), "x")], TODAY, CONFIG)[0]["step"], "Late run")
        later_start = cd.settings(dict(PLAN, day_start_hour=5))
        self.assertEqual(cd.health_problems([(stamp.replace(hour=6), "x")], TODAY, later_start), [])

    def test_rerun_later_in_the_day_is_not_a_late_run(self):
        # The day was already closed by the 03:00 run, so a manual run at 15:00 closes nothing.
        stamp = datetime.datetime(2026, 12, 2, 15, 0)
        entries = [(stamp, "puzzles: no unclosed day to check"), (stamp, "games: no unclosed day to check")]
        self.assertEqual(cd.health_problems(entries, TODAY, CONFIG), [])


class FakeReminders:
    # Stands in for the reminders CLI: "show" includes the completion stamp when present, "update"
    # applies the ops across the given lists, and "add" appends the TSV rows, so apply can run end to end
    # without touching Apple Reminders. A list that does not exist fails the whole call, as the CLI does.
    def __init__(self, rows, lists=None):
        self.rows = rows
        self.lists = set(LISTS.values()) if lists is None else set(lists)
        self.added = []
        self.commands = []

    def require(self, names):
        for name in names:
            if name not in self.lists:
                raise RuntimeError(f"{name!r} matched 0 lists.")

    def run(self, command, *names, stdin=None):
        self.commands.append((command, names))
        if command == "lists":
            return "\n".join(sorted(self.lists | {"Reminders"}))
        if command == "create-list":
            name, flag, like = names
            self.require([like])
            if name in self.lists:
                raise RuntimeError(f"a list named {name!r} already exists.")
            self.lists.add(name)
            return f"id-{name}"
        if command == "show":
            self.require(names)
            return "\n".join(
                "\t".join(
                    [r["id"], r["date"], "1" if r["completed"] else "0", r["title"], r["notes"].replace("\n", "\\n"), r["created"], r["list"]]
                    + ([r["completed_at"]] if r.get("completed_at") else [])
                )
                for r in self.rows
                if r["list"] in names
            )
        if command == "update":
            self.require(names)
            ops = json.loads(stdin)
            found = [next(r for r in self.rows if r["id"] == op["id"] and r["list"] in names) for op in ops]
            moves = [op["list"] for op in ops if "list" in op]
            self.require(moves)
            if any(move not in names for move in moves):
                raise RuntimeError("moves to a list that was not given")
            for op, row in zip(ops, found):
                if op.get("delete"):
                    self.rows.remove(row)
                    continue
                row.update(
                    {key: op[name] for name, key in (("newName", "title"), ("newDate", "date"), ("body", "notes"), ("completed", "completed"), ("list", "list")) if name in op}
                )
            return ""
        if command == "add":
            default, path = names
            with open(path, encoding="utf-8") as f:
                parsed = [line.split("\t") for line in f.read().splitlines()]
            self.require([default] + [fields[3] for fields in parsed if len(fields) > 3])
            created = []
            for date, title, notes, *target in parsed:
                row_id = f"new{len(self.rows)}"
                list_name = target[0] if target and target[0] else default
                self.rows.append(
                    {"id": row_id, "date": date, "completed": False, "title": title, "notes": notes.replace("\\n", "\n"), "created": "2026-12-02T00:00:00.000Z", "list": list_name}
                )
                self.added.append((date, title, notes))
                created.append("\t".join([row_id, date, title, list_name]))
            return "\n".join(created)
        raise AssertionError(f"unexpected reminders {command}")


def late_wake_job(folder):
    # Stand in for the other writer, holding the shared lock until the close starts waiting.
    folder = Path(folder)
    cd.INGEST_PATH = str(folder / "ingest.json")
    store = str(folder / "reminders.json")
    with cd.ingest_lock() as locked:
        if not locked:
            raise AssertionError("ingest could not take the lock")
        fake = FakeReminders(cd.load_json(store, None))
        url = cd.load_json(folder / "event.json", None)["payload"]["url"]
        (folder / "ready").touch()
        deadline = time.monotonic() + 8
        while not (folder / "go").exists():
            if time.monotonic() > deadline:
                raise AssertionError("close never started")
            time.sleep(0.01)
        note = "Full note with key moments\n" + url
        fake.run("update", "Games", stdin=json.dumps([dict(id="g1", completed=True, body=note)]))
        cd.save_json(store, fake.rows)


class FakeCloseTestCase(unittest.TestCase):
    result_fn = staticmethod(ck_result)

    # apply end to end on 12/2 at a fixed 03:13 log time, with temp files, the fake Reminders above
    # and no Chess.com call.
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path = lambda name: os.path.join(self.tmp, name)
        template = [{"name": "Rapid game 1", "body": "@game", "category": "games"}]
        cd.save_json(self.path("plan.json"), dict(PLAN, horizon_days=2, templates={"weekday": template, "saturday": template, "sunday": template}))
        cd.save_json(self.path("state.json"), {"closed_through": "2026-11-30", "carry": {}})
        cd.save_json(self.path("snapshot.json"), {"at": "x", "lessons": {"98/57": {"970301": 1}}})
        rows = [
            {"id": f"g{n}", "date": f"2026-12-0{n}", "completed": n == 1, "title": "Rapid game 1", "notes": "g", "created": "2026-11-30T00:00:00.000Z", "list": "Games"}
            for n in (1, 2, 3, 4)
        ]
        self.fake = FakeReminders(rows)
        self.logged = []
        self.board = FakeBoard(fixtures=False)
        os.mkdir(self.path("puzzles"))
        self.deck = Path(self.tmp) / "puzzles" / "external.jsonl"
        os.mkdir(self.path("plans"))
        cd.save_json(self.path("plans/2026-12-07.json"), {"chapters": ExtraRoundTest.TABLE})
        patches = {
            "PLAN_PATH": self.path("plan.json"),
            "INGEST_PATH": self.path("ingest.json"),
            "PLANS_DIR": self.path("plans"),
            "STATE_PATH": self.path("state.json"),
            "SLOTS_PATH": self.path("slots.json"),
            "DELETED_DIR": self.path("deleted"),
            "CK_SNAPSHOT_PATH": self.path("snapshot.json"),
            "CK_ATTEMPTS_PATH": self.path("ck_attempts.json"),
            "CK_MISSES_PATH": self.path("ck_misses.json"),
            "EXTERNAL_CARDS_PATH": str(self.deck),
            "STUDY_LOG_PATH": self.path("study_log.json"),
            "HEALTH_PATH": self.path("batch_health.json"),
            "LOG_PATH": self.path("run.log"),
            "run_reminders": self.fake.run,
            "fetch_rapid_games": lambda months, user: [],
            "load_attempts": self.board.load,
            "log": self.log,
        }
        stack = contextlib.ExitStack()
        for name, value in patches.items():
            stack.enter_context(mock.patch.object(cd, name, value))
        stack.enter_context(mock.patch.object(add_days, "run_reminders", self.fake.run))
        stack.enter_context(mock.patch.object(add_days, "SLOTS_PATH", self.path("slots.json")))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.addCleanup(stack.close)

    def mate_item(self, *, seeded=True, partial_min_share=1.0, slot_name="Simple Defense mate ×10",
                  aliases=(), item_title="Simple Defense mate ×10", **kwargs):
        self.result_fn = mate_result
        if seeded:
            snapshot = cd.load_json(cd.CK_SNAPSHOT_PATH, None)
            snapshot["lessons"].setdefault("42/85", {})
            cd.save_json(cd.CK_SNAPSHOT_PATH, snapshot)
        slot = {"name": slot_name, "aliases": list(aliases), "body": "@ck_mate_defense", "category": "puzzles"}
        self.plan = dict(self.plan, partial_min_share=partial_min_share,
                         templates={k: slots + [slot] for k, slots in self.plan["templates"].items()})
        cd.save_json(cd.PLAN_PATH, self.plan)
        row = dict(item("mate", item_title, **kwargs), list="Puzzles")
        self.fake.rows.append(row)
        return row

    def log(self, message):
        self.logged.append(message)
        with open(self.path("run.log"), "a", encoding="utf-8") as f:
            f.write(f"2026-12-02 03:13:52 {message}\n")

    def apply(self, result, dry_run=False, today="2026-12-02"):
        cd.save_json(self.path("ck_result.json"), result)
        args = argparse.Namespace(
            today=today, dry_run=dry_run, ck=self.path("ck_result.json")
        )
        cd.apply(args)
        return cd.load_json(self.path("batch_health.json"), None)


class CatchupTest(FakeCloseTestCase):
    def setUp(self):
        super().setUp()
        self.pending = Path(self.path("catchup_pending.jsonl"))
        self.games, self.events = [], []
        start, _ = cd.game_window(DAY, CONFIG)
        for n in (1, 2, 3):
            end = int(start) + n * 600
            game_id = f"9000000000{n:02d}"
            url = f"https://example.test/game/{game_id}"
            self.games.append(made_up_game(url, end, {"username": "example_player", "result": "win", "rating": 800 + n},
                                           {"username": f"opponent_{n}", "result": "resigned", "rating": 805}))
            payload = dict(id=game_id, url=url, end_time=end, result="win", rating=800 + n, time_control="900+10")
            self.events.append(dict(offset=10 - n, topic="chesscom.games", key=f"chesscom:{game_id}", payload=payload,
                                    created_at=datetime.datetime.fromtimestamp(end, ZONE).isoformat()))
        self.slots = [self.fake.rows[0]]
        self.slots[0]["completed"] = False
        self.played = self.games[:1]
        self.ingested = []
        self.calls = []
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(cd, "CATCHUP_PENDING_PATH", str(self.pending)))
        stack.enter_context(mock.patch.object(cd, "fetch_rapid_games", lambda months, user: self.played))

    def test_catchup_paths_share_the_configured_insights_home(self):
        cases = [
            ({}, "chess-insights", "chess-insights", "chess-events"),
            ({"CHESS_INSIGHTS_DIR": "~/insights"}, "insights", "insights", "chess-events"),
            ({"CHESS_INSIGHTS_HOME": "~/alternate"}, "chess-insights", "alternate", "chess-events"),
            ({"CHESS_INSIGHTS_DIR": "~/insights", "CHESS_INSIGHTS_HOME": "~/alternate", "CHESS_EVENTS_BIN": "~/bin/events"},
             "insights", "alternate", self.path("bin/events")),
        ]
        for env, checkout, folder, binary in cases:
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True, HOME=self.tmp), \
                 mock.patch.object(add_days, "BASE", self.path("scheduler")), mock.patch.object(sys, "path", sys.path[:]):
                spec = importlib.util.spec_from_file_location("close_day", cd.__file__)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                root = Path(self.tmp) / folder
                self.assertEqual(module.INSIGHTS_DIR, self.path(checkout))
                self.assertEqual(Path(module.PLANS_DIR), root / "data" / "plans")
                self.assertEqual(Path(module.INGEST_PATH), root / "data" / "ingest.json")
                self.assertEqual(module.CATCHUP_PENDING_PATH, self.path("scheduler/catchup_pending.jsonl"))
                self.assertEqual(module.POLL_COMMAND[0], binary)
                self.assertEqual(module.LOCK_TIMEOUT, 720)
                with module.ingest_lock() as held:
                    self.assertTrue(held)
                    self.assertTrue((root / "data" / "ingest.lock").is_file())

    def test_late_wake_close_keeps_full_note(self):
        store = self.path("reminders.json")
        cd.save_json(store, self.fake.rows)
        cd.save_json(self.path("event.json"), self.events[0])
        argv = [sys.executable, "-c", "import sys, test_close_day as t; t.late_wake_job(sys.argv[1])", self.tmp]
        job = subprocess.Popen(argv, cwd=EXAMPLE_PLAN.parent, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        go = Path(self.path("go"))
        waits = []

        def finish_job():
            if not go.exists():
                go.touch()
                out, err = job.communicate(timeout=8)
                self.assertEqual((job.returncode, out, err), (0, "", ""))

        def wait(seconds):
            waits.append(seconds)
            finish_job()

        def reminders(command, *names, stdin=None):
            # Without the lock, the close has prepared its short update by the time the job finishes.
            if command == "update":
                finish_job()
            self.fake.rows = cd.load_json(store, None)
            result = self.fake.run(command, *names, stdin=stdin)
            if command != "show":
                cd.save_json(store, self.fake.rows)
            return result

        try:
            deadline = time.monotonic() + 8
            while not os.path.exists(self.path("ready")):
                if job.poll() is not None or time.monotonic() > deadline:
                    finish_job()
                    self.fail("job did not reach the Games write")
                time.sleep(0.01)
            with mock.patch.object(cd, "time", wraps=time) as timer, mock.patch.object(cd, "LOCK_TIMEOUT", 5), \
                 mock.patch.object(cd, "run_reminders", reminders), mock.patch.object(add_days, "run_reminders", reminders):
                timer.sleep.side_effect = wait
                self.apply(ck_result([]))
            finish_job()
        finally:
            go.touch()
            if job.poll() is None:
                job.communicate(timeout=10)
        url = self.games[0]["url"]
        slot, = [r for r in cd.load_json(store, None) if r["list"] == "Games" and r["date"] == str(DAY)]
        self.assertEqual(slot["notes"], "Full note with key moments\n" + url)
        self.assertEqual((slot["id"], slot["completed"]), ("g1", True))
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], str(DAY))
        self.assertTrue(waits)
        self.assertIn("games: 2026-12-01..2026-12-01 checked, 0 item(s) filled", self.logged)

    def add_slot(self):
        slot = dict(self.slots[0], id=f"slot{len(self.slots)}", completed=False, notes="g")
        self.fake.rows.append(slot)
        self.slots.append(slot)

    def catchup(self, events, *replies, dry_run=False, pgrep=1, duration=0, poll_code=None):
        binary = self.path("fake-events")
        poll = (binary, "poll", "claude-session", "--topic", "chesscom.games")
        now = datetime.datetime(2026, 12, 2, 3, 13, tzinfo=ZONE)
        state = Path(cd.STATE_PATH).read_bytes()

        def run(argv, *, capture_output, text, cwd=None):
            self.assertTrue(capture_output and text)
            self.calls.append(argv)
            if argv[0] == binary:
                self.assertEqual(argv, poll)
                output = "".join(json.dumps(event) + "\n" for event in events)
                code = poll_code if poll_code is not None else (0 if events else 1)
                return subprocess.CompletedProcess(argv, code, output, "")
            if argv[0] == "pgrep":
                self.assertEqual(argv, ("pgrep", "-f", cd.INGEST_PATTERN))
                return subprocess.CompletedProcess(argv, pgrep, "", "")
            self.assertEqual(argv, (cd.UV, "run", "--project", cd.ANALYSIS_PROJECT, "python", "ingest.py", str(self.pending), "--close"))
            with cd.ingest_lock() as locked:
                self.assertTrue(locked, "catchup held the lock across its --close child")
            self.assertEqual(cwd, cd.INSIGHTS_DIR)
            line, = self.pending.read_text().splitlines()
            event = json.loads(line)
            reply = replies[len(self.ingested)]
            self.ingested.append(event)
            elapsed.return_value += duration
            if isinstance(reply, str):
                url = event["payload"]["url"]
                note = f"Full note with key moments\n{url}"
                if reply in ("slot", "upgrade"):
                    slot = self.slots[self.events.index(event)]
                    self.assertEqual(slot["completed"], reply == "upgrade")
                    self.fake.run("update", "Games", stdin=json.dumps([dict(id=slot["id"], completed=True, body=note)]))
                elif reply == "extra":
                    self.fake.rows.append(dict(item("extra", "Extra rapid", notes=note, completed=True), list="Games"))
                reply = {"games": [{"status": "done", "reminders": {"action": reply}}], "failure": None}
            return subprocess.CompletedProcess(argv, int(bool(reply.get("failure"))), json.dumps(reply), "")

        argv = ["close_day.py", "catchup"] + (["--dry-run"] if dry_run else [])
        with contextlib.ExitStack() as stack:
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(mock.patch.object(sys, "argv", argv))
            stack.enter_context(mock.patch.object(cd, "POLL_COMMAND", (binary, *cd.POLL_COMMAND[1:])))
            stack.enter_context(mock.patch.object(cd.subprocess, "run", run))
            clock = stack.enter_context(mock.patch.object(cd.datetime, "datetime", wraps=datetime.datetime))
            clock.now.return_value = now
            elapsed = stack.enter_context(mock.patch.object(cd.time, "monotonic", return_value=100))
            args = cd.parse_args()
            cd.COMMANDS[args.command](args)
        self.assertEqual([call for call in self.calls if call[0] == binary], [poll])
        self.assertEqual(Path(cd.STATE_PATH).read_bytes(), state)
        return output.getvalue().splitlines()

    def test_empty_poll_is_quiet(self):
        self.assertEqual(self.catchup([]), [])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.fake.commands, [])
        self.assertFalse(any(p.exists() for p in (self.pending, Path(cd.LOG_PATH), Path(cd.HEALTH_PATH))))

    def test_already_noted_game_leaves_apply_unchanged(self):
        self.slots[0].update(completed=True, notes="My note\n" + self.games[0]["url"])
        saved = self.slots[0].copy()
        self.assertEqual(self.catchup(self.events[:1]), [])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.fake.commands, [("show", tuple(LISTS.values()))])
        self.assertFalse(any(p.exists() for p in (self.pending, Path(cd.LOG_PATH), Path(cd.HEALTH_PATH))))
        health = self.apply(ck_result([]))
        self.assertEqual(set(health["sources"]), {"close_day"})
        self.assertIn("games: 2026-12-01..2026-12-01 checked, 0 item(s) filled", self.logged)
        self.assertEqual(self.slots[0], saved)

    def test_only_missing_slot_is_noted_and_apply_still_flags_unreported_extra(self):
        self.played = self.games
        self.add_slot()
        self.slots[0].update(completed=True, notes=self.games[0]["url"])
        self.catchup(self.events[:2], "slot")
        self.assertEqual(self.ingested, self.events[1:2])
        self.assertEqual(json.loads(self.pending.read_text()), self.events[1])
        health = self.apply(ck_result([]))
        line = "catchup: 2026-12-01 https://example.test/game/900000000002: noted"
        self.assertEqual(health["sources"]["catchup"]["lines"], [line])
        self.assertEqual(health["sources"]["catchup"]["problems"], [])
        self.assertEqual(self.logged.count(line), 1)
        self.assertIn("games: 2026-12-01..2026-12-01 checked, 0 item(s) filled", self.logged)
        self.assertIn("games: 2026-12-01 has 1 rapid game(s) with no item: https://example.test/game/900000000003", self.logged)
        self.assertEqual(self.slots[0]["notes"], self.games[0]["url"])
        self.assertTrue(self.slots[1]["completed"])
        self.assertEqual(self.slots[1]["notes"], "Full note with key moments\nhttps://example.test/game/900000000002")

    def test_extra_is_noted_once(self):
        self.played = self.games[:2]
        self.slots[0].update(completed=True, notes=self.games[0]["url"])
        self.catchup([self.events[1], dict(self.events[1], offset=20)], "extra")
        self.assertEqual(self.ingested, self.events[1:2])
        health = self.apply(ck_result([]))
        self.assertTrue(health["ok"])
        self.assertEqual(health["sources"]["catchup"]["lines"], ["catchup: 2026-12-01 https://example.test/game/900000000002: noted"])

    def assert_fallback(self, outcome, index=0):
        line = f"catchup: {DAY} {self.games[index]['url']}: {outcome}"
        self.assertEqual(self.logged.count(line), 1)
        self.assertFalse(self.slots[index]["completed"])
        health = self.apply(ck_result([]))
        self.assertFalse(health["ok"])
        section = health["sources"]["catchup"]
        self.assertEqual(section["lines"][index], line)
        self.assertEqual(section["problems"], health["problems"])
        self.assertEqual([(p["step"], p["line"]) for p in section["problems"]], [("Rapid game note", line)])
        self.assertEqual((section["item"], section["weekly"]), ("add", "none"))
        self.assertTrue(self.slots[index]["completed"])
        previous = self.games[index - 1] if index else None
        self.assertEqual(self.slots[index]["notes"], "g\n\n" + cd.game_block(self.games[index], previous, DAY, CONFIG))

    def test_battery(self):
        self.catchup(self.events[:1], {"skipped": "battery", "games": []})
        self.assert_fallback("skipped: battery")

    def test_ingest_running(self):
        self.catchup(self.events[:1], pgrep=0)
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.ingested, [])
        self.assert_fallback("skipped: ingest running")

    def test_ingest_lock_busy_after_pgrep(self):
        self.catchup(self.events[:1], {"skipped": "ingest running", "games": []})
        self.assertEqual([argv[0] for argv in self.calls[1:]], ["pgrep", cd.UV])
        self.assert_fallback("skipped: ingest running")

    def test_ingest_progress_skips_only_verified_games(self):
        self.slots[0].update(completed=True, notes=self.games[0]["url"])
        cd.save_json(cd.INGEST_PATH, {
            "chesscom:900000000001": {"status": "done", "day": str(DAY), "item_id": self.slots[0]["id"]},
            "chesscom:900000000002": {"status": "failed"},
        })
        before = Path(cd.INGEST_PATH).read_bytes()
        self.catchup(self.events[:2], {"skipped": "already done", "games": []})
        self.assertEqual(self.ingested, self.events[1:2])
        self.assertEqual([argv[0] for argv in self.calls[1:]], ["pgrep", cd.UV])
        self.assertIn(f"catchup: {DAY} {self.games[1]['url']}: skipped: already done", self.logged)
        self.assertEqual(Path(cd.INGEST_PATH).read_bytes(), before)

    def test_done_progress_cannot_hide_unticked_quoted_or_missing_game(self):
        self.add_slot()
        self.add_slot()
        self.slots[0].update(completed=False, notes=self.games[0]["url"])
        self.slots[1].update(completed=True, notes=f"Compared with {self.games[1]['url']} by hand")
        self.slots[2].update(completed=True, notes="Missing URL")
        cd.save_json(cd.INGEST_PATH, {
            event["key"]: {"status": "done", "day": str(DAY), "item_id": slot["id"]}
            for event, slot in zip(self.events, self.slots)
        })
        lines = self.catchup(self.events, dry_run=True)
        self.assertEqual(lines, [f"catchup: {DAY} {game['url']}: would run ingest.py --close" for game in self.games])

    def test_duplicate_game_items_cannot_hide_a_conflict(self):
        self.add_slot()
        for slot in self.slots:
            slot.update(completed=True, notes=self.games[0]["url"])
        self.assertEqual(len(self.catchup(self.events[:1], dry_run=True)), 1)

    def test_oldest_first_until_five_minutes(self):
        self.played = self.games
        self.add_slot()
        self.add_slot()
        self.catchup(self.events[::-1], "slot", "slot", duration=150)
        self.assertEqual(self.ingested, self.events[:2])
        self.assertEqual([call[0] for call in self.calls[1:]], ["pgrep", cd.UV, "pgrep", cd.UV])
        self.assertEqual(json.loads(self.pending.read_text()), self.events[1])
        self.assert_fallback("skipped: time budget", index=2)

    def test_deferred(self):
        self.catchup(self.events[:1], {"games": [{"status": "deferred"}]})
        self.assert_fallback("skipped: deferred")

    def test_existing_reports_already_ticked(self):
        self.catchup(self.events[:1], "existing")
        self.assert_fallback("skipped: already ticked")

    def test_extra_keeps_manual_tick(self):
        self.slots[0].update(notes="Manual note", completed=True)
        self.catchup(self.events[:1], "extra")
        health = self.apply(ck_result([]))
        self.assertTrue(health["ok"])
        self.assertEqual(self.slots[0]["notes"], "Manual note")

    def test_auto_checked_block_goes_to_ingest_for_upgrade(self):
        self.slots[0].update(completed=True, notes=cd.game_block(self.games[0], None, DAY, CONFIG))
        self.catchup(self.events[:1], "upgrade")
        self.assertEqual(self.ingested, self.events[:1])
        self.assertIn(f"catchup: {DAY} {self.games[0]['url']}: noted", self.logged)
        self.assertIn("Full note", self.slots[0]["notes"])

    def test_failure_reports_step_exit_and_continues(self):
        self.played = self.games[:2]
        self.add_slot()
        self.catchup(self.events[:2], {"failure": {"step": "build_review", "exit": 7}}, "slot")
        self.assertEqual(self.ingested, self.events[:2])
        self.assert_fallback("failed: build_review (exit 7)")
        self.assertEqual(self.slots[1]["notes"], "Full note with key moments\nhttps://example.test/game/900000000002")

    def test_incomplete_summary_cannot_claim_a_note(self):
        self.catchup(self.events[:1], {"games": []})
        self.assert_fallback("failed: ingest (exit 1)")

    def test_nonzero_ingest_exit_cannot_claim_a_note(self):
        completed = subprocess.CompletedProcess

        def failed_ingest(argv, code, stdout, stderr):
            return completed(argv, 1 if argv[0] == cd.UV else code, stdout, stderr)

        with mock.patch.object(subprocess, "CompletedProcess", failed_ingest):
            self.catchup(self.events[:1], {"games": [{"status": "done", "reminders": {"action": "slot"}}]})
        self.assert_fallback("failed: ingest (exit 1)")

    def test_process_check_failure_does_not_launch(self):
        self.catchup(self.events[:1], pgrep=2)
        self.assertFalse(self.pending.exists())
        self.assert_fallback("failed: pgrep (exit 2)")

    def test_poll_error_is_not_an_empty_queue(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.catchup([], poll_code=2)
        self.assertEqual(len(self.calls), 1)

    def test_dry_run_filters_training_days_list_and_exact_url_without_writes(self):
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        first, second, third = self.events
        start, end = cd.game_window(DAY, CONFIG)
        first["payload"]["end_time"] = start - 1
        second["payload"]["end_time"] = end - 1
        self.fake.rows.extend([item("other", "Study", notes=second["payload"]["url"]),
                               dict(item("other-day", "Earlier", day=TODAY, notes=second["payload"]["url"]), list="Games"),
                               dict(item("manual", "Manual", notes=third["payload"]["url"], completed=True), list="Games")])
        self.slots[0]["notes"] = second["payload"]["url"] + "0"
        ignored = [{"topic": "other"}]
        for n, stamp in enumerate((end, start - 86401), 10):
            game_id = f"9000000000{n:02d}"
            ignored.append(dict(third, key=f"chesscom:{game_id}", payload=dict(
                third["payload"], id=game_id, url=f"https://example.test/game/{game_id}", end_time=stamp)))
        before = {p: p.read_bytes() for p in Path(self.tmp).rglob("*") if p.is_file()}
        output = self.catchup([third, second, first] + ignored, dry_run=True)
        self.assertEqual(output, [
            "catchup: 2026-11-30 https://example.test/game/900000000001: would run ingest.py --close",
            "catchup: 2026-12-01 https://example.test/game/900000000002: would run ingest.py --close",
        ])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.fake.commands, [("show", tuple(LISTS.values()))])
        self.assertEqual(before, {p: p.read_bytes() for p in Path(self.tmp).rglob("*") if p.is_file()})

    def test_ingest_pattern_matches_only_the_script(self):
        for command in ("python ingest.py pending.jsonl --commit", "/venv/bin/python3.13 /work/insights/ingest.py pending",
                        "uv run --project /board python ./ingest.py pending --close", "Python -I -B ingest.py"):
            self.assertRegex(command, cd.INGEST_PATTERN)
        for command in ("python test_ingest.py", "python tests/test_ingest_close.py", "pytest tests/test_ingest.py",
                        "pytest ingest.py", "python -m pytest /work/ingest.py", "python -m unittest test_ingest.py",
                        "python close_day.py catchup", "python /work/close_day.py apply", "python ingest.py.bak",
                        "python other_ingest.py", "python ingestXpy", f"pgrep -f {cd.INGEST_PATTERN}"):
            self.assertNotRegex(command, cd.INGEST_PATTERN)


class LegacyAttempts(FakeCloseTestCase):
    def test_close_with_an_older_unbackfilled_row_leaves_it_alone(self):
        # M010: an older row without item_id stays untouched while the new extra's attempt gets its id.
        legacy = {"day": "2026-11-30", "course": 98, "lesson": 57, "theme": None, "task_id": 5, "progress": 0.5}
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {}, "attempts": [dict(legacy)]})
        result = ck_result(ExtraRoundTest.pointed(90, 1, points=65))
        self.apply(result)
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        extra, = [row for row in self.fake.rows if row["list"] == "Chess King" and row["completed"]]
        self.assertEqual(attempts[0], legacy)
        self.assertEqual([a["task_id"] for a in attempts[1:]], [1])
        self.assertEqual(attempts[1]["item_id"], extra["id"])


class RoundAttemptTest(FakeCloseTestCase):
    def check_course_26_hold(self, result, baseline=False):
        if not baseline:
            cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": {key: {} for key in ect_counts()}})
        past = item("ect", PlannedRounds.ALL, notes=PlannedRounds.ALL_INSTRUCTION)
        future = dict(past, id="future", date=str(TODAY), day=TODAY)
        old = item("old", "Chess King: Attack 2 tasks", notes="Difficulty 30~40")
        self.fake.rows.extend([past.copy(), future.copy(), old])
        result["new"].append(solve(11, 1, course=24, lesson=95))
        self.apply(result)
        self.assertIn(past, self.fake.rows)
        self.assertIn(future, self.fake.rows)
        self.assertNotIn(old, self.fake.rows)
        self.assertTrue(any(line.startswith("ck: 1 past item(s) checked (1 partial)") for line in self.logged))
        carried, = cd.load_json(cd.STATE_PATH, None)["carry"]["ck"]
        self.assertEqual(carried["name"], "Chess King: Attack 1 tasks (left)")
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual([(a["course"], a["item_id"]) for a in tracker["attempts"]], [(24, "old")])
        self.assertEqual(tracker["seen"]["26/3"], [11] if baseline else [])

    def test_course_26_error_holds_rounds_during_carry(self):
        self.check_course_26_hold(dict(ck_result([solve(11, 1, course=26, lesson=3)]), allAttackError="timeout"))

    def test_course_26_budget_stop_holds_rounds_during_carry(self):
        self.check_course_26_hold(dict(ck_result([]), allAttack=None, allAttackError="course 26 read budget exhausted"))

    def test_missing_course_26_section_holds_rounds_during_carry(self):
        result = ck_result([])
        del result["allAttack"]
        self.check_course_26_hold(result)

    def test_course_26_baseline_holds_rounds_during_carry(self):
        self.check_course_26_hold(dict(ck_result([solve(11, 1, course=26, lesson=3)]), allAttack=ect_counts(1)), baseline=True)
        self.assertIn("ck-attack: absorbed 1 baseline solve(s)", self.logged)
        self.assertFalse(any("extra round(s)" in line for line in self.logged))
        self.assertFalse(any(title.startswith("Chess King: Attack") for _, title, _ in self.fake.added))
        self.assertFalse(any(row["completed"] and cd.is_all_attack(row, CONFIG) for row in self.fake.rows))
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]["26/3"], {"11": 1})

    def test_malformed_course_26_readouts_hold_rounds_without_seeding(self):
        past = item("past", PlannedRounds.ALL, notes=PlannedRounds.ALL_INSTRUCTION)
        future = item("future", PlannedRounds.ALL, TODAY, notes=PlannedRounds.ALL_INSTRUCTION)
        self.fake.rows.extend([past.copy(), future.copy()])
        snapshot = cd.load_json(cd.CK_SNAPSHOT_PATH, None)
        solved = solve(11, 1, course=26, lesson=3)
        short = ect_counts(1)
        del short["26/2"]
        for case, counts, solves, error in (
            ("63 lessons", short, [solved], "incomplete course 26 readout"),
            ("duplicate id", ect_counts(1), [solved, solved], "invalid course 26 solves"),
            ("missing task", ect_counts(1), [dict(solved, progress=0.5)], "invalid course 26 solves"),
            ("unlisted lesson", ect_counts(), [dict(solved, lesson=71)], "incomplete course 26 solves"),
        ):
            with self.subTest(case=case):
                self.logged.clear()
                cd.save_json(cd.CK_SNAPSHOT_PATH, snapshot)
                Path(cd.CK_ATTEMPTS_PATH).unlink(missing_ok=True)
                self.apply(dict(ck_result(solves), allAttack=counts))
                self.assertIn(f"ck-attack: not read ({error})", self.logged)
                self.assertIn(past, self.fake.rows)
                self.assertIn(future, self.fake.rows)
                tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
                self.assertEqual(tracker["attempts"], [])
                self.assertFalse(cd.all_attack_lessons(tracker["seen"]))
                self.assertFalse(cd.all_attack_lessons(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]))

    @unittest.skipUnless(NODE, "node is not installed")
    def test_course_26_solved_count_mismatch_holds_rounds_and_blocks_full_baseline(self):
        browser = SnippetTest()
        fixture = browser.ect_page()
        fixture["taskLists"]["26/3"][0]["isSolved"] = False
        past = item("past", PlannedRounds.ALL, notes=PlannedRounds.ALL_INSTRUCTION)
        future = item("future", PlannedRounds.ALL, TODAY, notes=PlannedRounds.ALL_INSTRUCTION)
        self.fake.rows.extend([past.copy(), future.copy()])
        for full in (False, True):
            with self.subTest(full=full):
                self.logged.clear()
                result, _ = browser.attack_page(fixture, {}, full=full)
                self.assertEqual(result["allAttackError"], "incomplete task list: 26/3")
                if full:
                    path = self.path("full.json")
                    cd.save_json(path, result)
                    cd.save_snapshot(argparse.Namespace(json=path))
                else:
                    self.assertFalse(any(s["course"] == 26 for s in result["new"]))
                    self.apply(dict(result, at=ck_result([])["at"]))
                self.assertIn("ck-attack: not read (incomplete task list: 26/3)", self.logged)
                self.assertIn(past, self.fake.rows)
                self.assertIn(future, self.fake.rows)
                self.assertFalse(cd.all_attack_lessons(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]))
                tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, {"attempts": [], "seen": {}})
                self.assertFalse(any(a["course"] == 26 for a in tracker["attempts"]))
                self.assertFalse(cd.all_attack_lessons(tracker["seen"]))

    @unittest.skipUnless(NODE, "node is not installed")
    def test_course_26_budget_stop_then_retry_credits_and_checkpoints_once(self):
        browser = SnippetTest()
        fixture = browser.ect_page()
        row = item("ect", PlannedRounds.ALL, TODAY, notes=PlannedRounds.ALL_INSTRUCTION)
        self.fake.rows.append(row)
        lessons = {key: {} for key in ect_counts()}
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": lessons})
        result, _ = browser.attack_page(dict(fixture, elapsed={"26/2": 13000, "26/3": 12001}), {})
        self.assertIn("budget", result["allAttackError"])
        self.apply(dict(result, at=ck_result([])["at"]))
        snapshot = cd.load_json(cd.CK_SNAPSHOT_PATH, None)
        self.assertEqual(snapshot["pool"]["new"], {"10": 1, "30": 2, "40": 1})
        self.assertEqual(cd.all_attack_lessons(snapshot["lessons"]), lessons)
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual(cd.all_attack_lessons(tracker["seen"]), cd.lesson_ids(lessons))
        self.assertFalse(any(a["course"] == 26 for a in tracker["attempts"]))
        self.assertEqual(row["title"], PlannedRounds.ALL)
        result, _ = browser.attack_page(fixture, {})
        self.apply(dict(result, at=ck_result([])["at"]))
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual([(a["task_id"], a["item_id"]) for a in tracker["attempts"] if a["course"] == 26],
                         [(21, "ect"), (970302, "ect")])
        lessons.update({"26/2": {"21": 1}, "26/3": {"970302": 0.5}})
        self.assertEqual(cd.all_attack_lessons(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]), lessons)
        self.assertEqual(cd.all_attack_lessons(tracker["seen"]), cd.lesson_ids(lessons))
        self.assertEqual(row["title"], "Chess King: Attack ECT 2 8 tasks (left)")

    def test_course_26_baseline_retries_keeps_misses_then_credits_by_course(self):
        row = item("ect", PlannedRounds.ALL, TODAY, notes=PlannedRounds.ALL_INSTRUCTION)
        other = item("old", "Chess King: Attack 1 tasks", notes="Difficulty 50~70")
        self.fake.rows.extend([row, other])
        miss = solve(11, 0.5, course=26, lesson=3, task={"fen": MADE_UP_FEN, "line": ["Rd8#"]})
        result = dict(ck_result([miss, solve(11, 1, course=24)]), allAttack=ect_counts(2))
        health = self.apply(result)
        self.assertIn("Chess King course 26", [p["step"] for p in health["problems"]])
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertNotIn("26/3", tracker["seen"])
        self.assertNotIn("26/3", cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"])
        self.assertTrue(other["completed"])
        self.assertEqual([a["item_id"] for a in tracker["attempts"]], ["old"])
        self.assertNotIn("family", tracker["attempts"][0])
        self.assertEqual(cd.load_json(cd.CK_MISSES_PATH, []), [])
        self.apply(dict(result, allAttack=ect_counts(1)))
        after = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual(after["seen"]["26/3"], [11])
        self.assertEqual(after["attempts"], tracker["attempts"])
        self.assertEqual(json.loads(self.deck.read_text())["id"], "ck-26-11")
        self.assertEqual(row["notes"], PlannedRounds.ALL_INSTRUCTION)
        fresh = dict(miss, id=12)
        self.apply(dict(ck_result([fresh]), allAttack=ect_counts(2), allAttackError="timeout"))
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None), after)
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]["26/3"], {"11": 0.5})
        self.apply(dict(ck_result([fresh]), allAttack=ect_counts(2)))
        attempt = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"][-1]
        self.assertEqual((attempt["course"], attempt["family"], attempt["item_id"], attempt["band"]), (26, "attack_all", "ect", [50, 70]))
        self.assertEqual(row["title"], "Chess King: Attack ECT 2 9 tasks (left)")
        self.assertEqual([m["id"] for m in cd.load_json(cd.CK_MISSES_PATH, [])], ["ck-26-11", "ck-26-12"])

    def test_failed_course_26_does_not_finish_a_ticked_round_or_move_seen(self):
        row = item("ect", PlannedRounds.ALL, completed=True, notes=PlannedRounds.ALL_INSTRUCTION)
        self.fake.rows.append(row)
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"26/3": [15]}, "attempts": []})
        self.apply(dict(ck_result([]), allAttackError="timeout"))
        self.assertEqual(row["notes"], PlannedRounds.ALL_INSTRUCTION)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["seen"]["26/3"], [15])

    def test_count_attempt_ignores_difficulty_in_result_notes(self):
        # A count round has a band in its title and result history, with no difficulty in its instructions.
        self.fake.rows.append(item("mixed", "Chess King: Mixed defense 1 tasks (60~80)",
                                   notes="Open the lesson.\n\n[Outcome · 11/30]\nDifficulty 60~80\n\n[Result · 12/1]\nDifficulty 30~40"))
        result = ck_result([dict(solve(11, 0.8), points=65)], {"98/57": "Defense"})
        self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 98, "lesson": 57, "theme": "Defense", "task_id": 11, "progress": 0.8,
             "band": None, "at": result["at"], "points": 65, "item_id": "mixed"},
        ])

    def test_count_attempts_ignore_difficulty_in_progress_and_reason_blocks(self):
        # Each round mentions difficulty only in its progress or planning notes.
        self.fake.rows.extend([
            item("mixed", "Chess King: Mixed defense 1 tasks", notes="Open the lesson.\n\n[Progress · 12/1]\nDifficulty 30~40"),
            item("attack", "Chess King: Attack 1 tasks", notes="Open the lesson.\n\n[Reason · 12/7 · 1/12]\nDifficulty 60~70"),
        ])
        result = ck_result([solve(11, 1), solve(12, 1, course=24, lesson=95)])
        self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 98, "lesson": 57, "theme": None, "task_id": 11, "progress": 1,
             "band": None, "at": result["at"], "points": None, "item_id": "mixed"},
            {"day": str(DAY), "course": 24, "lesson": 95, "theme": None, "task_id": 12, "progress": 1,
             "band": None, "at": result["at"], "points": None, "item_id": "attack"},
        ])

    def test_same_chapter_attempts_follow_first_n_order(self):
        # The due round takes the first two solves of chapter 5 and the upcoming round takes the third.
        cd.save_json(cd.PLAN_PATH, dict(PLAN, horizon_days=2))
        self.fake.rows.extend([
            item("ahead", "Chess King: Attack 1 tasks", TODAY, notes="Chapter 5. Difficulty 60~70"),
            item("due", "Chess King: Attack 2 tasks", notes="Chapter 5. Difficulty 40–50"),
        ])
        first, second, third = ExtraRoundTest.pointed(90, 3, first=11, points=62)
        result = ck_result([third, first, second])
        self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 902, "theme": None, "task_id": 13, "progress": 1,
             "band": [40, 50], "at": result["at"], "points": 64, "item_id": "due"},
            {"day": str(DAY), "course": 24, "lesson": 900, "theme": None, "task_id": 11, "progress": 1,
             "band": [40, 50], "at": result["at"], "points": 62, "item_id": "due"},
            {"day": str(DAY), "course": 24, "lesson": 901, "theme": None, "task_id": 12, "progress": 1,
             "band": [60, 70], "at": result["at"], "points": 63, "item_id": "ahead"},
        ])

    def test_range_attempt_credits_only_the_solved_position(self):
        # Only the solve at position 7 belongs to the partial Level round, even though both solves share a lesson.
        self.fake.rows.append(item("level", "Chess King: Defense Level 3 #6~7", notes="Difficulty 30~40"))
        result = ck_result([dict(solve(11, 0.8), points=35), dict(solve(12, 1), points=None)])
        result["ranges"] = [{"course": 98, "lesson": 57, "tasks": [[6, 10, False, 0, None], [7, 11, True, 0.8, None]]}]
        self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 98, "lesson": 57, "theme": None, "task_id": 11, "progress": 0.8,
             "band": None, "at": result["at"], "points": 35, "item_id": "level"},
            {"day": str(DAY), "course": 98, "lesson": 57, "theme": None, "task_id": 12, "progress": 1,
             "band": None, "at": result["at"], "points": None, "item_id": None},
        ])

    def test_overlapping_position_is_credited_to_the_first_range_settled(self):
        # Both Level rounds include position 7, and the close settles the 6–7 range first.
        self.fake.rows.extend([
            item("second", "Chess King: Defense Level 3 #7~8"),
            item("first", "Chess King: Defense Level 3 #6~7"),
        ])
        result = ck_result([solve(11, 1)])
        result["ranges"] = [{"course": 98, "lesson": 57, "tasks": [[6, 10, False, 0, None], [7, 11, True, 1, None], [8, 12, False, 0, None]]}]
        self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 98, "lesson": 57, "theme": None, "task_id": 11, "progress": 1,
             "band": None, "at": result["at"], "points": None, "item_id": "first"},
        ])

    def test_close_saves_the_band_when_the_created_extra_cannot_be_matched(self):
        # Reminders returns changed notes for the new extra, so the close saves its band with a null item ID.
        add_completed = cd.add_completed

        def changed_notes(plan, items, rows):
            made = add_completed(plan, items, rows)
            made[0]["notes"] = "Edited after creation."
            return made

        result = ck_result(ExtraRoundTest.pointed(90, 1, points=65))
        with mock.patch.object(cd, "add_completed", changed_notes):
            self.apply(result)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900, "theme": None, "task_id": 1, "progress": 1,
             "band": [60, 70], "at": result["at"], "points": 65, "item_id": None},
        ])

    def test_same_title_extras_without_points_get_their_own_ids(self):
        # Two chapters produce the same unbanded title, and Reminders shows the extras in reverse creation order.
        chapters = dict.fromkeys(("80", "90"), ExtraRoundTest.TABLE["90"])
        cd.save_json(self.path("plans/2026-12-07.json"), {"chapters": chapters})
        result = ck_result(PlannedRounds.solves(90, 1, first=11) + PlannedRounds.solves(80, 1, first=22))

        def show(command, *names, stdin=None):
            output = self.fake.run(command, *names, stdin=stdin)
            return "\n".join(reversed(output.splitlines())) if command == "show" else output

        with mock.patch.object(cd, "run_reminders", show):
            self.apply(result)
        extras = [row for row in self.fake.rows if row["list"] == "Chess King"]
        self.assertEqual([row["title"] for row in extras], ["Chess King: Attack 1 tasks (king defenders)"] * 2)
        ids = {row["notes"].splitlines()[-1]: row["id"] for row in extras}
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900, "theme": None, "task_id": n, "progress": 1,
             "band": None, "at": result["at"], "points": None, "item_id": ids[f"clean tasks id {n} (1.00)"]}
            for n in (11, 22)
        ])


class AttackPoolTest(FakeCloseTestCase):
    def test_apply_saves_chapter_totals_and_an_older_snippet_keeps_them(self):
        cd.save_json(self.path("plans/2026-12-07.json"), {"chapters": {"80": {"short": "discovered check"}}})
        lessons = {
            "81": {"chapter": 80, "solved": 2, "total": 30, "new": {"30": 25, "20": 3}},
            "82": {"chapter": 80, "solved": 0, "total": 6, "new": {"20": 4, "10": 2}},
            "83": {"chapter": 80, "solved": 3, "total": 3, "new": {}},
            "95": {"chapter": 90, "solved": 0, "total": 30, "new": None},
            "96": {"chapter": 90, "solved": 1, "total": 4, "new": {"40": 3}},
        }
        result = dict(ck_result([]), attackPool={"chapters": [80, 90], "lessons": lessons}, attackPoolError=None)
        status = self.apply(result)
        self.assertTrue(status["ok"])
        pool = cd.load_json(cd.CK_SNAPSHOT_PATH, {})["pool"]
        self.assertEqual(pool["attack"], {
            "at": result["at"], "day": "2026-12-02", "lessons": lessons, "error": None,
            "chapters": {
                "80": {"new": {"10": 2, "20": 7, "30": 25}, "lessons": 3, "unscanned": 0},
                "90": {"new": {"40": 3}, "lessons": 2, "unscanned": 1},
            },
        })
        self.assertEqual([line for line in self.logged if line.startswith("ck-pool:")], [
            "ck-pool: New tasks by difficulty in 2 lesson(s): none",
            "ck-pool: attack discovered check: 10~20 2 · 20~30 7 · 30~40 25 (3 lesson(s))",
            "ck-pool: attack 90: 40~50 3 (2 lesson(s), 1 not counted yet)",
        ])
        self.logged.clear()
        later = dict(ck_result([]), at="2026-12-02T18:12:00.000Z", pool={"new": {"30": 10}, "lessons": 5})
        self.apply(later, today="2026-12-03")
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, {})["pool"], {
            "at": later["at"], "day": "2026-12-03", "new": {"30": 10}, "lessons": 5, "attack": pool["attack"],
        })
        self.assertEqual([line for line in self.logged if line.startswith("ck-pool:")],
                         ["ck-pool: New tasks by difficulty in 5 lesson(s): 30~40 10"])
        self.assertEqual(cd.pool_record(dict(later, pool=None), ZONE, pool), {"attack": pool["attack"]})

    def test_prepare_scans_past_unseeded_course_26_ids_and_preserves_other_seen_ids(self):
        path = Path(self.path("snippet.js"))
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"98/57": [7], "26/3": [15]}, "attempts": []})
        with mock.patch.object(cd, "CK_SNIPPET_PATH", path):
            cd.prepare(argparse.Namespace(full=False, misses=False))
            self.assertIn('const KNOWN = {"98/57": [7]};', path.read_text())
            cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": {key: {} for key in ect_counts()}})
            cd.prepare(argparse.Namespace(full=False, misses=False))
            self.assertIn('const KNOWN = {"98/57": [7], "26/3": [15]};', path.read_text())

    def test_full_baseline_marks_course_26_seen_and_prepares_its_misses(self):
        path = self.path("full.json")
        args = argparse.Namespace(json=path)
        lessons = {key: {} for key in ect_counts()}
        lessons["26/3"] = {"15": 0.5}
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"98/57": [7]}, "attempts": []})
        result = dict(ok=True, full=True, at="2026-12-03T04:00:00+09:00", lessons=lessons)
        cd.save_json(path, result)
        cd.save_snapshot(args)
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual((tracker["attempts"], tracker["seen"]["26/3"], tracker["seen"]["98/57"]), ([], [15], [7]))
        snippet = Path(self.path("misses.js"))
        with mock.patch.object(cd, "CK_MISSES_SNIPPET_PATH", snippet):
            cd.prepare(argparse.Namespace(full=False, misses=True, limit=10))
        self.assertIn("const MISSES = [[26, 3, 15]];", snippet.read_text())
        cd.save_json(path, dict(result, lessons={"26/3": {}}))
        with self.assertRaises(RuntimeError):
            cd.save_snapshot(args)
        cd.save_json(path, dict(result, lessons={"24/95": {}}))
        cd.save_snapshot(args)
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]["26/3"], {"15": 0.5})
        cd.save_json(path, dict(result, lessons={"24/95": {"16": 1}}, allAttackError="timeout"))
        cd.save_snapshot(args)
        self.assertIn("ck-attack: not read (timeout)", self.logged)
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"], dict(lessons, **{"24/95": {"16": 1}}))
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None), tracker)

    def test_snapshot_command_replaces_solves_and_keeps_the_existing_pool(self):
        path = self.path("full.json")
        result = {"ok": True, "full": True, "at": "2026-12-03T04:00:00+09:00", "lessons": {"24/95": {"970201": 1}}}
        cd.save_json(path, result)
        lessons = {"95": {"chapter": 90, "solved": 1, "total": 2, "new": {"10": 1}}}
        pool = cd.pool_record(dict(ck_result([]), attackPool={"chapters": [90], "lessons": lessons}), ZONE)
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"at": "earlier", "lessons": {"98/57": {}}, "pool": pool})
        with mock.patch.object(sys, "argv", ["close_day.py", "snapshot", path]):
            args = cd.parse_args()
            cd.COMMANDS[args.command](args)
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, None), {"at": result["at"], "lessons": result["lessons"], "pool": pool})

    def test_prepare_requests_lines_for_a_ticked_range_with_only_progress(self):
        self.fake.rows.append(dict(item("r", "Chess King: Defense Level 3 #1~3", completed=True,
                                        notes="[Progress · 12/1] 1/3 solved"), list="Chess King"))
        path = self.path("snippet.js")
        with mock.patch.object(cd, "CK_SNIPPET_PATH", path), mock.patch.object(cd.datetime, "date", wraps=datetime.date) as clock:
            clock.today.return_value = TODAY
            cd.prepare(argparse.Namespace(full=False, misses=False))
        self.assertIn('const RANGES = [{"course": 98, "lesson": 57, "from": 1, "to": 3, "lines": true}];',
                      Path(path).read_text(encoding="utf-8"))

    def test_prepare_renders_plan_chapters_and_the_saved_lesson_cache(self):
        cd.save_json(self.path("plans/2026-12-14.json"), {"chapters": {"69": {"short": "pin"}, "109": {"short": "fork"}}})
        cache = {"95": {"chapter": 90, "solved": 4, "total": 6, "new": None}}
        path = self.path("snippet.js")
        args = argparse.Namespace(full=False, misses=False)
        with mock.patch.object(cd, "CK_SNIPPET_PATH", path):
            for pool, expected in ((None, {}), ({"attack": {"lessons": cache}}, cache)):
                cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": {}, "pool": pool})
                cd.prepare(args)
                snippet = Path(path).read_text(encoding="utf-8")
                self.assertIn("const ATTACK_CHAPTERS = [69, 90, 109];", snippet)
                self.assertIn(f"const ATTACK_CACHE = {json.dumps(expected)};", snippet)


class ReportHealthTest(FakeCloseTestCase):
    CAP = "apply_plan: placements did not settle after 7 passes"
    CRASH = "close_day apply error: made-up crash"
    ATTACK = "attack pool: discovered check is maxed at 30~40 (pooled 30 tasks 0.95); its rounds go to double check"
    ATTACK_LINE = ("· Chess King attack pool: Review the affected attack rounds at the weekly check "
                   "(discovered check is maxed at 30~40 (pooled 30 tasks 0.95); its rounds go to double check)")
    CRASH_LINE = "· Close script error: Check run.log (made-up crash)"
    plan = dict(PLAN, templates=dict(PLAN["templates"], sunday=SLOTS + [
        {"name": "Weekly check", "aliases": ["Weekly review"], "body": "@weekly_check"},
    ]))

    def report(self, *lines, today=TODAY, source="close_day", dry_run=False):
        cd.report_health(today, [(None, line) for line in lines], dry_run, self.plan, CONFIG, source=source)
        return cd.load_json(cd.HEALTH_PATH, None)

    def test_stats_snapshot_fetch_failure_under_14_days_is_only_recorded(self):
        for age in (1, 7, 13):
            with self.subTest(age=age):
                line = f"Stats snapshot: fetch failed (GetOverviewStats http 400), using 2026-12-01.json ({age} days old)"
                today = datetime.date(2026, 12, 1) + datetime.timedelta(days=age)
                health = self.report(line, today=today, source="save_stats")
                self.assertEqual(health["sources"]["save_stats"]["lines"], [line])
                self.assertEqual(health["problems"], [])
                self.assertEqual(self.fake.added, [])

    def test_stats_snapshot_fetch_failure_warns_with_the_snapshot_age(self):
        for age in (14, 15, 100):
            with self.subTest(age=age):
                line = f"Stats snapshot: fetch failed (GetOverviewStats http 400), using 2026-12-01.json ({age} days old)"
                today = datetime.date(2026, 12, 1) + datetime.timedelta(days=age)
                health = self.report(line, today=today, source="save_stats")
                self.assertEqual(health["sources"]["save_stats"]["item"], "add")
                self.assertEqual(self.fake.rows[-1]["title"], "⚠️ Overnight close problem: Stats snapshot")
                self.assertEqual(self.fake.rows[-1]["notes"], f"[Problem · {cd.day_label(today)}]\n"
                                 f"· Stats snapshot: not refreshed (GetOverviewStats http 400); still using 2026-12-01.json, {age} days old")

    def test_stats_snapshot_fetch_failure_warns_without_a_snapshot(self):
        health = self.report("Stats snapshot: fetch failed (challenge), no snapshot found", source="save_stats")
        self.assertEqual(health["sources"]["save_stats"]["item"], "add")
        self.assertEqual(self.fake.rows[-1]["title"], "⚠️ Overnight close problem: Stats snapshot")
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n"
                         "· Stats snapshot: not refreshed (challenge); no snapshot found")

    def test_stats_snapshot_each_reason_raises_one_problem(self):
        for reason in ("challenge", "wrong page", "no player id", "GetTacticsStats http 0", "GetOpeningsStats http 503"):
            with self.subTest(reason=reason):
                line = f"Stats snapshot: fetch failed ({reason}), using 2026-12-01.json (20 days old)"
                health = self.report(line, today=datetime.date(2026, 12, 21), source="save_stats")
                fix = f"not refreshed ({reason}); still using 2026-12-01.json, 20 days old"
                self.assertEqual(health["problems"], [{"step": "Stats snapshot", "fix": fix, "line": line}])
                self.assertEqual(health["sources"]["save_stats"]["weekly"], "none")
        self.assertEqual(len(self.fake.added), 1)

    def test_stats_snapshot_fixes_do_not_mention_sign_in(self):
        for _, step, fix in cd.HEALTH_RULES:
            if step == "Stats snapshot":
                self.assertNotIn("sign", fix.lower())
                self.assertNotIn("weekly check", fix.lower())

    def test_ingest_pause_adds_one_warning_with_resume_command(self):
        line = "ingest: claude-session offset 42 game 900000000042 upsert_games exit 7 paused"
        for bad in ("prefix " + line, line + " extra", line.replace("claude-session", "review"),
                    line.replace("42 game", "x game"), line.replace("paused", "attempt 1")):
            self.assertEqual(cd.health_problems([(None, bad)], TODAY, CONFIG), [])
        for _ in range(2):
            health = self.report(line, source="ingest")
        self.assertEqual(health["sources"]["ingest"]["lines"], [line])
        self.assertEqual(len(self.fake.added), 1)
        warning = self.fake.rows[-1]
        self.assertEqual(warning["list"], LISTS["general"])
        self.assertIn("claude-session offset 42 paused, game 900000000042, upsert_games exit 7", warning["notes"])
        self.assertEqual(warning["notes"].count("ingest.py --resume 42"), 1)

    def test_planner_pass_cap_adds_one_warning_with_the_pass_count(self):
        health = self.report(self.CAP)
        fix = "Check tonight's apply_plan output and fix the affected rounds by hand (stopped after 7 passes)"
        self.assertEqual(health["problems"], [{"step": "Planner did not settle", "fix": fix, "line": self.CAP}])
        self.assertFalse(health["ok"])
        self.assertEqual([title for _, title, _ in self.fake.added], ["⚠️ Overnight close problem: Planner did not settle"])
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n· Planner did not settle: " + fix)

    def assert_reband_warning(self, pool, held_rounds):
        detail = f"re-band did not settle for 3 round(s); kept: {held_rounds}"
        line = f"{pool} pool: {detail}"
        fix = f"Review the held rounds at the weekly check; a 0-New round can't be played as written ({detail})"
        health = self.report(line)
        self.assertEqual(health["problems"], [{"step": "Re-band did not settle", "fix": fix, "line": line}])
        self.assertEqual([title for _, title, _ in self.fake.added], ["⚠️ Overnight close problem: Re-band did not settle"])
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n· Re-band did not settle: " + fix)

    def test_attack_reband_adds_one_warning_for_held_rounds(self):
        self.assert_reband_warning("attack", "12/7(Mon) ① double check 60~70 (0 New), "
                                   "12/7(Mon) ② double check 50~70 (12 New), 12/8(Tue) ① double check 50~70 (12 New)")

    def test_mixed_reband_adds_one_warning_for_held_rounds(self):
        self.assert_reband_warning("mixed", "12/8(Tue) ② mixed defense 60~70 (0 New), "
                                   "12/9(Wed) ① mixed defense 20~40 (20 New), 12/9(Wed) ② mixed defense 30~40 (15 New)")

    def test_other_pool_messages_keep_their_steps(self):
        health = self.report(
            "attack pool: no full counts for discovered check yet; its band follows the range only",
            "mixed pool: 30~40 has 25 new tasks for 3 open round(s), 30 needed (12/5 readout)",
        )
        self.assertEqual([p["step"] for p in health["problems"]], ["Chess King attack pool", "Chess King mixed pool low"])

    def test_repeating_a_report_writes_nothing(self):
        # Repeat after a clean run, a warning addition, and a warning update.
        for lines in ((), (self.CAP,), (self.CAP, self.CRASH)):
            with self.subTest(lines=lines):
                previous = self.report(*lines)
                previous["at"] = previous["sources"]["close_day"]["at"] = "2026-12-02T03:12:00+09:00"
                cd.save_json(cd.HEALTH_PATH, previous)
                self.logged.clear()
                self.fake.commands.clear()
                with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
                    self.assertEqual(self.report(*lines), previous)
                save.assert_not_called()
                self.assertEqual(self.logged, [])
                self.assertTrue(all(command == "show" for command, _ in self.fake.commands))

    def test_duplicate_lines_are_written_once_to_each_reminder(self):
        weekly = item("weekly", "Weekly check", TODAY)
        self.fake.rows.append(weekly)
        self.report(self.CRASH, self.CRASH, self.ATTACK, self.ATTACK)
        warning, = [row for row in self.fake.rows if row["title"] == "⚠️ Overnight close problem: Close script error"]
        self.assertEqual((warning["notes"].splitlines().count(self.CRASH_LINE),
                          weekly["notes"].splitlines().count(self.ATTACK_LINE)), (1, 1))

    def test_yesterdays_open_warning_is_preserved_when_todays_is_added(self):
        yesterday = item("yesterday", "⚠️ Overnight close problem: Chess King readout", DAY, notes="Owner notes")
        self.fake.rows.append(dict(yesterday))
        self.report(self.CRASH)
        self.assertEqual([(date, title) for date, title, _ in self.fake.added],
                         [(TODAY.isoformat(), "⚠️ Overnight close problem: Close script error")])
        self.assertIn(yesterday, self.fake.rows)

    def test_resolved_problems_leave_the_saved_report(self):
        both = self.report(self.CAP, self.CRASH)
        remaining = self.report(self.CAP)
        self.assertEqual(remaining["sources"]["close_day"]["lines"], [self.CAP])
        self.assertEqual(remaining["problems"], both["problems"][:1])
        self.assertEqual(self.logged[-1], "health: 1 problem(s): Planner did not settle; warning item already")
        clean = self.report()
        self.assertEqual((clean["ok"], clean["problems"], clean["sources"]["close_day"]["item"]), (True, [], "none"))

    def test_new_problem_updates_the_warning_and_the_saved_report(self):
        self.report(self.CAP)
        self.fake.commands.clear()
        health = self.report(self.CAP, self.CRASH)
        self.assertEqual(health["sources"]["close_day"]["lines"], [self.CAP, self.CRASH])
        self.assertEqual([p["step"] for p in health["problems"]], ["Planner did not settle", "Close script error"])
        self.assertEqual(health["sources"]["close_day"]["item"], "update")
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "update"])
        self.assertIn("Check run.log (made-up crash)", self.fake.rows[-1]["notes"])

    def test_changed_line_order_rewrites_an_otherwise_identical_report(self):
        self.report("study: nothing new", "shift: nothing to move")
        health = self.report("shift: nothing to move", "study: nothing new")
        self.assertEqual(health["sources"]["close_day"]["lines"], ["shift: nothing to move", "study: nothing new"])
        self.assertEqual(self.logged, ["health: ok", "health: ok"])

    def test_same_problem_recreates_a_missing_warning(self):
        self.report(self.CAP)
        self.fake.rows.pop()
        self.fake.commands.clear()
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            health = self.report(self.CAP)
        save.assert_called_once_with(cd.HEALTH_PATH, health)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "add"])
        self.assertEqual(health["sources"]["close_day"]["item"], "add")

    def test_item_follows_add_then_failed_then_already(self):
        # M038 (skip ignores item) keeps "add" after the failed read; M031 (normalise any item) keeps "failed".
        self.assertEqual(self.report(self.CAP)["sources"]["close_day"]["item"], "add")
        with mock.patch.object(cd, "run_reminders", side_effect=RuntimeError("show failed")):
            self.assertEqual(self.report(self.CAP)["sources"]["close_day"]["item"], "failed (show failed)")
        self.assertEqual(self.report(self.CAP)["sources"]["close_day"]["item"], "already")

    def test_failed_warning_add_and_update_record_the_write_error(self):
        def fail_write(command, *names, stdin=None):
            if command in ("add", "update"):
                raise RuntimeError(f"{command} failed")
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(add_days, "run_reminders", fail_write), mock.patch.object(cd, "run_reminders", fail_write):
            self.assertEqual(self.report(self.CRASH)["sources"]["close_day"]["item"], "failed (add failed)")
            self.fake.rows.append(item("warning", "⚠️ Overnight close problem: Earlier problem", TODAY))
            self.assertEqual(self.report(self.CRASH)["sources"]["close_day"]["item"], "failed (update failed)")

    def test_failed_first_read_marks_only_the_affected_items(self):
        failed = "failed (first read failed)"
        with mock.patch.object(cd, "run_reminders", side_effect=RuntimeError("first read failed")):
            for lines, expected in (
                ((self.CRASH,), (failed, "none")),
                ((self.ATTACK,), ("none", failed)),
                ((self.CRASH, self.ATTACK), (failed, failed)),
            ):
                with self.subTest(lines=lines):
                    section = self.report(*lines)["sources"]["close_day"]
                    self.assertEqual((section["item"], section["weekly"]), expected)

    def test_a_repeated_update_rewrites_the_report_and_logs(self):
        # M027: a second identical "update" (warning edited by hand in between) must still save and log.
        self.report(self.CAP)
        before = self.fake.rows[-1]["notes"]
        self.report(self.CAP, self.CRASH)
        self.fake.rows[-1]["notes"] = before
        self.logged.clear()
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            health = self.report(self.CAP, self.CRASH)
        self.assertEqual(health["sources"]["close_day"]["item"], "update")
        save.assert_called_once()
        self.assertEqual(self.logged, ["health: 2 problem(s): Planner did not settle · Close script error; warning item update"])

    def test_identical_lines_on_the_next_day_record_the_new_day(self):
        # M037 (skip ignores today) and M048 (today -> None).
        self.report("study: nothing new")
        tomorrow = TODAY + datetime.timedelta(days=1)
        self.assertEqual(self.report("study: nothing new", today=tomorrow)["today"], tomorrow.isoformat())

    def test_unreadable_or_non_object_health_file_is_replaced(self):
        # M039 (except OSError only) and M040 (truthy instead of dict): hand-corrupted files only.
        for text in ("{", "[1]"):
            with self.subTest(text=text):
                Path(cd.HEALTH_PATH).write_text(text, encoding="utf-8")
                health = self.report()
                self.assertEqual((health["ok"], health["sources"]["close_day"]["item"]), (True, "none"))

    def test_sources_keep_their_order_when_apply_plan_recovers(self):
        first = self.report(self.CAP, source="apply_plan")
        both = self.report(self.CRASH, source="close_day")
        sources = both["sources"]
        self.assertEqual(list(sources), ["apply_plan", "close_day"])
        self.assertEqual(sources["apply_plan"], first["sources"]["apply_plan"])
        self.assertEqual([p["line"] for p in both["problems"]], [self.CAP, self.CRASH])
        self.assertEqual(self.logged[-1], "health: 2 problem(s): Planner did not settle · Close script error; warning item update")

        clean = self.report("placements settled", source="apply_plan")
        self.assertEqual(list(clean["sources"]), ["apply_plan", "close_day"])
        self.assertEqual(clean["sources"]["close_day"], sources["close_day"])
        self.assertEqual(clean["sources"]["apply_plan"], {
            "at": clean["at"], "problems": [], "item": "none", "weekly": "none", "lines": ["placements settled"],
        })
        self.assertEqual(clean["problems"], sources["close_day"]["problems"])
        self.assertFalse(clean["ok"])
        self.assertEqual(self.logged[-1], "health: 1 problem(s): Close script error")

    def test_clean_apply_plan_logs_the_close_problem(self):
        self.report(self.CRASH)
        self.report(source="apply_plan")
        self.assertEqual(self.logged, [
            "health: 1 problem(s): Close script error; warning item add",
            "health: 1 problem(s): Close script error",
        ])

    def test_dry_run_prints_the_merged_day_without_saving(self):
        self.report(self.CRASH)
        previous = self.report(self.CAP, source="apply_plan")
        with contextlib.redirect_stdout(io.StringIO()) as output, mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            health = self.report(self.CRASH, self.ATTACK, source="apply_plan", dry_run=True)
        self.assertEqual(output.getvalue().splitlines()[-1],
                         "health: 3 problem(s): Close script error · Chess King attack pool; warning item update; weekly check item missing")
        self.assertEqual(health, previous)
        save.assert_not_called()
        self.assertEqual(len(self.logged), 2)

    def test_dry_run_repeats_the_merged_line_for_an_unchanged_section(self):
        self.report(self.CRASH)
        self.report("placements settled", source="apply_plan")
        logged = self.logged[-1]
        self.assertEqual(logged, "health: 1 problem(s): Close script error")
        path = Path(cd.HEALTH_PATH)
        before = path.read_bytes()

        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.report("placements settled", source="apply_plan", dry_run=True)
        self.assertEqual(output.getvalue().splitlines(), [logged])
        self.assertEqual(path.read_bytes(), before)

    def test_new_training_day_drops_other_sources(self):
        self.report(self.CRASH)
        self.report(source="plan_week")
        tomorrow = TODAY + datetime.timedelta(days=1)
        health = self.report(today=tomorrow, source="plan_week")
        self.assertEqual(list(health["sources"]), ["plan_week"])
        self.assertEqual((health["today"], health["ok"], health["problems"]), (tomorrow.isoformat(), True, []))

    def test_old_report_is_replaced_on_the_same_day(self):
        old = {"today": TODAY.isoformat(), "at": "old", "ok": True, "problems": [], "item": "none", "lines": []}
        cd.save_json(cd.HEALTH_PATH, old)
        health = self.report()
        self.assertEqual(set(health), {"today", "at", "ok", "problems", "sources"})
        self.assertEqual(health["sources"], {"close_day": {
            "at": health["at"], "problems": [], "item": "none", "weekly": "none", "lines": [],
        }})
        self.assertEqual(self.logged, ["health: ok"])

    def test_malformed_section_discards_all_saved_sources(self):
        clean = self.report(source="apply_plan")["sources"]["apply_plan"]
        for sources in ({"close_day": "garbage"},
                        {"apply_plan": clean, "close_day": {}},
                        {"plan_week": {"problems": []}, "close_day": {"problems": "garbage"}}):
            with self.subTest(sources=sources):
                cd.save_json(cd.HEALTH_PATH, {"today": TODAY.isoformat(), "sources": sources})
                health = self.report(source="apply_plan")
                self.assertEqual(health["sources"], {"apply_plan": dict(clean, at=health["at"])})
                self.assertTrue(health["ok"])
                self.assertEqual(health["problems"], [])

    def test_weekly_skip_compares_only_the_calling_source(self):
        weekly = item("weekly", "Weekly check", TODAY, notes="Coaching notes")
        self.fake.rows.append(weekly)
        self.report(self.ATTACK, source="plan_week")
        previous = self.report(self.CRASH)
        self.logged.clear()
        self.fake.commands.clear()
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            self.assertEqual(self.report(self.ATTACK, source="plan_week"), previous)
        save.assert_not_called()
        self.assertEqual(self.logged, [])
        self.assertTrue(all(cmd == "show" for cmd, _ in self.fake.commands))

        weekly["notes"] = "Coaching notes"
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            restored = self.report(self.ATTACK, source="plan_week")
        save.assert_called_once_with(cd.HEALTH_PATH, restored)
        self.assertEqual(self.logged, ["health: 2 problem(s): Chess King attack pool · Close script error; weekly check item update"])

    def test_weekly_target_accepts_today_and_the_next_later_date(self):
        yesterday = item("yesterday", "Weekly check", DAY)
        today = item("today", "Weekly check", TODAY)
        tomorrow = item("tomorrow", "Weekly check", TODAY + datetime.timedelta(days=1))
        self.assertIs(cd.weekly_item([tomorrow, yesterday, today], TODAY, self.plan), today)
        self.assertIs(cd.weekly_item([yesterday, tomorrow], TODAY, self.plan), tomorrow)

    def test_warning_only_report_leaves_the_open_weekly_item_alone(self):
        weekly = item("weekly", "Weekly check", TODAY, notes="Owner notes")
        self.fake.rows.append(dict(weekly))
        section = self.report(self.CRASH)["sources"]["close_day"]
        self.assertEqual((section["item"], section["weekly"]), ("add", "none"))
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n" + self.CRASH_LINE)
        self.assertIn(weekly, self.fake.rows)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "add"])
        self.assertEqual(self.logged, ["health: 1 problem(s): Close script error; warning item add"])

    def test_weekly_target_uses_stream_order_among_open_dated_items(self):
        target = item("early", "Weekly review", TODAY)
        others = [
            item("past", "Weekly check", DAY),
            dict(item("undated", "Weekly check"), date=""),
            item("done", "Weekly check", TODAY, completed=True),
            item("future", "Weekly check", TODAY + datetime.timedelta(days=1)),
            item("later-slot", "Weekly check", TODAY),
            item("other-title", "Daily check", TODAY),
            dict(item("outside", "Weekly check", TODAY), list="Personal"),
        ]
        self.fake.rows.extend(others + [target])
        cd.save_json(cd.SLOTS_PATH, {"done": 0, "other-title": 0, "outside": 0, "early": 1, "later-slot": 2})
        self.report(self.ATTACK)
        self.assertEqual(target["notes"], "link\n\n[Problem · 12/2]\n" + self.ATTACK_LINE)
        self.assertTrue(all(row["notes"] == "link" for row in others))
        self.assertEqual(self.fake.added, [])

    def test_mixed_report_rereads_notes_after_writing_the_warning(self):
        other = "attack pool: another held round"
        other_line = "· Chess King attack pool: Review the affected attack rounds at the weekly check (another held round)"
        weekly = item("weekly", "Weekly check", TODAY, notes=other_line)
        self.fake.rows.append(weekly)
        changed = "Coach on phone: " + self.ATTACK_LINE + " (reviewed)\nOwner notes"

        def edit_on_second_read(command, *names, stdin=None):
            if command == "show" and self.fake.commands:
                weekly["notes"] = changed
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", side_effect=edit_on_second_read) as run:
            health = self.report(self.ATTACK, self.CRASH, other)
        body = changed + "\n\n[Problem · 12/2]\n" + other_line
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "add", "show", "update"])
        self.assertEqual(json.loads(run.call_args.kwargs["stdin"]), [{"id": "weekly", "body": body}])
        self.assertEqual(weekly["notes"], body)
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n" + self.CRASH_LINE)
        section = health["sources"]["close_day"]
        self.assertEqual((section["item"], section["weekly"]), ("add", "update"))
        self.assertEqual(self.logged, [
            "health: 3 problem(s): Chess King attack pool · Close script error; warning item add; weekly check item update",
        ])

    def test_weekly_problems_without_a_target_join_the_warning(self):
        health = self.report(self.ATTACK, self.CRASH)
        section = health["sources"]["close_day"]
        self.assertEqual((section["item"], section["weekly"]), ("add", "missing"))
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n" + self.ATTACK_LINE + "\n" + self.CRASH_LINE)
        self.assertEqual(self.logged, [
            "health: 2 problem(s): Chess King attack pool · Close script error; warning item add; weekly check item missing",
        ])

    def test_failed_weekly_reread_preserves_phone_notes_and_writes_nothing(self):
        weekly = item("weekly", "Weekly check", TODAY, notes="Original notes")
        self.fake.rows.append(weekly)

        def edit_then_fail(command, *names, stdin=None):
            result = self.fake.run(command, *names, stdin=stdin)
            if command == "show":
                if len(self.fake.commands) > 1:
                    raise RuntimeError("weekly read failed")
                weekly["notes"] = "Edited on phone"
            return result

        with mock.patch.object(cd, "run_reminders", edit_then_fail):
            section = self.report(self.ATTACK)["sources"]["close_day"]
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertEqual(weekly["notes"], "Edited on phone")
        self.assertEqual((section["item"], section["weekly"]), ("none", "failed (weekly read failed)"))

    def test_failed_weekly_reread_keeps_weekly_lines_out_of_the_warning(self):
        self.fake.rows.append(item("weekly", "Weekly check", TODAY))

        def fail_second_show(command, *names, stdin=None):
            result = self.fake.run(command, *names, stdin=stdin)
            if command == "show" and self.fake.commands.count(("show", names)) == 2:
                raise RuntimeError("weekly read failed")
            return result

        with mock.patch.object(cd, "run_reminders", fail_second_show):
            section = self.report(self.CRASH, self.ATTACK)["sources"]["close_day"]
        self.assertEqual((section["item"], section["weekly"]), ("add", "failed (weekly read failed)"))
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "add", "show"])
        self.assertEqual(self.fake.rows[-1]["notes"], "[Problem · 12/2]\n" + self.CRASH_LINE)

    def test_failed_weekly_update_preserves_the_warning_verdict(self):
        self.fake.rows.append(item("weekly", "Weekly check", TODAY))

        def fail_update(command, *names, stdin=None):
            if command == "update":
                raise RuntimeError("made-up weekly failure")
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", fail_update):
            health = self.report(self.CRASH, self.ATTACK)
        section = health["sources"]["close_day"]
        self.assertEqual((section["item"], section["weekly"]), ("add", "failed (made-up weekly failure)"))
        self.assertEqual(self.report(self.CRASH, self.ATTACK)["sources"]["close_day"]["weekly"], "update")

    def test_weekly_check_completed_between_reads_falls_back_to_the_warning(self):
        weekly = item("weekly", "Weekly check", TODAY)
        self.fake.rows.append(weekly)

        def complete_after_warning(command, *names, stdin=None):
            if command == "show" and self.fake.added:
                weekly["completed"] = True
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", complete_after_warning):
            health = self.report(self.CRASH, self.ATTACK)
        section = health["sources"]["close_day"]
        self.assertEqual((section["weekly"], section["item"]), ("missing", "update"))
        self.assertEqual(weekly["notes"], "link")
        self.assertEqual(len(self.fake.added), 1)
        self.assertEqual(self.fake.rows[-1]["notes"],
                         "[Problem · 12/2]\n" + self.CRASH_LINE + "\n\n[Problem · 12/2]\n" + self.ATTACK_LINE)

    def test_live_attack_pool_report_is_idempotent_across_training_days(self):
        today = datetime.date(2026, 12, 8)
        weekly = item("sunday", "Weekly check", datetime.date(2026, 12, 13), notes="Owner notes")
        self.fake.rows.append(weekly)
        first = self.report(self.ATTACK, today=today, source="apply_plan")
        body = "Owner notes\n\n[Problem · 12/8]\n" + self.ATTACK_LINE
        self.assertEqual(weekly["notes"], body)
        self.assertEqual(self.fake.added, [])
        self.assertEqual(first["sources"]["apply_plan"]["item"], "none")
        self.assertEqual(self.logged, ["health: 1 problem(s): Chess King attack pool; weekly check item update"])

        self.fake.commands.clear()
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save:
            self.assertEqual(self.report(self.ATTACK, today=today, source="apply_plan"), first)
            save.assert_not_called()
            tomorrow = self.report(self.ATTACK, today=today + datetime.timedelta(days=1), source="apply_plan")
            save.assert_called_once_with(cd.HEALTH_PATH, tomorrow)
        self.assertEqual((tomorrow["today"], tomorrow["sources"]["apply_plan"]["weekly"]), ("2026-12-09", "already"))
        self.assertEqual(self.logged[1:], ["health: 1 problem(s): Chess King attack pool; weekly check item already"])
        self.assertTrue(all(cmd == "show" for cmd, _ in self.fake.commands))
        self.assertEqual(weekly["notes"], body)

    def test_dry_run_prints_every_route_before_the_changes(self):
        weekly = item("sunday", "Weekly check", datetime.date(2026, 12, 6))
        self.fake.rows.append(weekly)
        for warning_id in ("new", "existing"):
            if warning_id == "existing":
                self.fake.rows.append(item("existing", "⚠️ Old warning", TODAY, completed=True))
            with self.subTest(warning_id=warning_id), contextlib.redirect_stdout(io.StringIO()) as output:
                self.report(self.CRASH, self.ATTACK, dry_run=True)
                lines = output.getvalue().splitlines()
                self.assertEqual(lines[:2], [
                    f"route warning item {warning_id} 2026-12-02: " + self.CRASH_LINE,
                    "route weekly check item sunday 2026-12-06: " + self.ATTACK_LINE,
                ])
                self.assertTrue(lines[2].startswith("add " if warning_id == "new" else "update "))
                self.assertEqual(json.loads(lines[-2].removeprefix("update ")), {
                    "id": "sunday", "body": "link\n\n[Problem · 12/2]\n" + self.ATTACK_LINE,
                })
        self.assertEqual(self.fake.added, [])
        self.assertTrue(all(cmd == "show" for cmd, _ in self.fake.commands))
        self.assertFalse(Path(cd.HEALTH_PATH).exists())
        self.assertFalse(Path(cd.LOG_PATH).exists())


class ApplyHealthTest(FakeCloseTestCase):
    def test_apply_waits_then_reads_and_logs_elapsed_time(self):
        with contextlib.ExitStack() as holder, mock.patch.object(cd, "time") as timer, mock.patch.object(cd, "LOCK_TIMEOUT", 4):
            timer.monotonic.return_value = 10
            self.assertTrue(holder.enter_context(cd.ingest_lock()))

            def wait(seconds):
                self.assertEqual(seconds, 1)
                self.assertEqual(self.fake.commands, [])
                timer.monotonic.return_value += seconds
                if timer.monotonic.return_value == 12:
                    holder.close()

            timer.sleep.side_effect = wait
            health = self.apply(ck_result([]))
        self.assertIn("close_day apply: waited 2s for ingest lock", self.logged)
        self.assertTrue(health["ok"])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], str(DAY))

    def test_apply_timeout_still_writes_and_warns_once(self):
        with cd.ingest_lock() as held, mock.patch.object(cd, "LOCK_TIMEOUT", 2), mock.patch.object(cd, "time") as timer:
            self.assertTrue(held)
            timer.monotonic.side_effect = [0, 0, 1, 2]
            health = self.apply(ck_result([]))
        line = "close_day apply: ingest lock held > 12 min (waited 2s), continuing"
        self.assertEqual(self.logged.count(line), 1)
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], str(DAY))
        problem, = health["problems"]
        self.assertEqual((problem["step"], problem["line"]), ("Ingest lock", line))
        warning, = [r for r in self.fake.rows if r["title"].startswith("⚠️")]
        self.assertEqual(warning["notes"].count(line), 1)

    def test_apply_holds_one_lock_through_health_and_progress(self):
        lock = cd.ingest_lock
        seen = []
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(cd, "LOCK_TIMEOUT", 0))
            acquire = stack.enter_context(mock.patch.object(cd, "ingest_lock", wraps=lock))
            for name in ("load_close_inputs", "update_close_items", "save_close_progress", "add_pending_items", "report_health"):
                def check(*args, function=getattr(cd, name), **kwargs):
                    with lock() as available:
                        self.assertFalse(available, function.__name__)
                    seen.append(function.__name__)
                    return function(*args, **kwargs)

                stack.enter_context(mock.patch.object(cd, name, check))
            self.apply(ck_result([]))
            acquire.assert_called_once()
        self.assertEqual(seen, ["load_close_inputs", "update_close_items", "save_close_progress", "add_pending_items", "report_health"])
        with lock() as available:
            self.assertTrue(available)

    def test_skipped_writers_reach_next_close_warning_once(self):
        lines = []
        with cd.ingest_lock() as held, mock.patch.object(cd, "LOCK_TIMEOUT", 0):
            self.assertTrue(held)
            for writer in ("ck-now", "apply_plan", "plan_week", "save_stats"):
                lines.append(f"{writer}: ingest lock held > 12 min (waited 0s), skipped")
                with cd.ingest_lock(writer) as locked:
                    self.assertFalse(locked)
        self.assertEqual(self.logged, lines)
        self.assertTrue(all(cd.LOCK_SKIPPED.fullmatch(line) for line in lines))
        self.assertEqual(self.fake.commands, [])
        self.assertFalse(os.path.exists(cd.HEALTH_PATH))
        self.assertEqual(cd.health_problems([(None, line + " extra") for line in lines], TODAY, CONFIG), [])
        health = self.apply(ck_result([]))
        self.assertEqual([p["line"] for p in health["problems"]], lines)
        warning, = [r for r in self.fake.rows if r["title"].startswith("⚠️")]
        for line in lines:
            self.assertEqual(warning["notes"].count(line), 1)
        self.assertTrue(self.apply(ck_result([]))["ok"])

    def test_failed_skip_warning_stays_pending_until_delivery(self):
        line = "plan_week: ingest lock held > 12 min (waited 720s), skipped"
        self.log(line)
        with mock.patch.object(cd, "write_health_warning", return_value="failed (offline)"):
            self.assertEqual(self.apply(ck_result([]))["sources"]["close_day"]["item"], "failed (offline)")
        self.assertEqual(self.apply(ck_result([]))["sources"]["close_day"]["item"], "add")
        self.log(line)
        self.apply(ck_result([]))
        self.assertTrue(self.apply(ck_result([]))["ok"])
        warning, = [r for r in self.fake.rows if r["title"].startswith("⚠️")]
        self.assertEqual(warning["notes"].count(line), 1)

    def test_normal_apply_records_only_the_close_day_section(self):
        health = self.apply(ck_result([]))
        self.assertEqual(set(health["sources"]), {"close_day"})
        self.assertTrue(health["sources"]["close_day"]["lines"])

    def test_apply_error_records_close_day_beside_the_planner_section(self):
        cd.report_health(TODAY, [], False, PLAN, CONFIG, source="plan_week")
        previous = cd.load_json(cd.HEALTH_PATH, None)["sources"]["plan_week"]
        lock, report = cd.ingest_lock, cd.report_health

        def check(*args, **kwargs):
            with lock() as available:
                self.assertFalse(available)
            return report(*args, **kwargs)

        with mock.patch.object(cd, "close", side_effect=RuntimeError("made-up crash")), \
             mock.patch.object(cd, "report_health", check), mock.patch.object(cd, "ingest_lock", wraps=lock) as acquire:
            with self.assertRaisesRegex(RuntimeError, "made-up crash"):
                self.apply(ck_result([]))
            acquire.assert_called_once()
        with lock() as available:
            self.assertTrue(available)
        health = cd.load_json(cd.HEALTH_PATH, None)
        self.assertEqual(health["sources"]["plan_week"], previous)
        section = health["sources"]["close_day"]
        self.assertEqual(section["lines"], ["close_day apply error: made-up crash"])
        self.assertEqual((section["item"], section["weekly"]), ("add", "none"))
        self.assertEqual(section["problems"], health["problems"])

    def test_a_foreign_row_in_either_close_read_aborts_before_any_reminder_write(self):
        foreign = "\nstray\t2026-12-02\t1\tVideo: sample\tNotes\t\tOther list\t2026-12-01T13:00:00Z"
        error = "unexpected reminder list 'Other list' for stray"
        verdict = f"failed ({error})"
        before = Path(cd.STATE_PATH).read_bytes()
        for bad_read in (1, 2):
            with self.subTest(bad_read=bad_read):
                self.fake.commands.clear()
                Path(cd.HEALTH_PATH).unlink(missing_ok=True)
                Path(cd.LOG_PATH).unlink(missing_ok=True)

                def show(command, *names, stdin=None):
                    rows = self.fake.run(command, *names, stdin=stdin)
                    return rows + foreign if command == "show" and len(self.fake.commands) >= bad_read else rows

                with mock.patch.object(cd, "run_reminders", show), mock.patch.object(cd, "shift_streams") as shift:
                    with self.assertRaises(ValueError) as raised:
                        self.apply(ck_result([]))
                self.assertEqual(str(raised.exception), error)
                shift.assert_not_called()
                self.assertEqual(self.fake.commands, [("show", tuple(LISTS.values()))] * (bad_read + 1))
                self.assertEqual(Path(cd.STATE_PATH).read_bytes(), before)
                health = cd.load_json(cd.HEALTH_PATH, None)
                self.assertFalse(health["ok"])
                self.assertIn(f"close_day apply error: {error}", health["sources"]["close_day"]["lines"])
                self.assertEqual(health["sources"]["close_day"]["item"], verdict)
                self.assertIn(f"health: 1 problem(s): Close script error; warning item {verdict}",
                              Path(cd.LOG_PATH).read_text(encoding="utf-8"))

    def test_failed_readout_adds_one_warning_item_and_a_rerun_adds_none(self):
        status = self.apply({"ok": False, "error": "fetchTask timeout 98/57/-1"})
        self.assertEqual([title for _, title, _ in self.fake.added], ["⚠️ Overnight close problem: Chess King readout"])
        self.assertEqual(self.fake.added[0][0], "2026-12-02")
        self.assertEqual(self.fake.rows[-1]["list"], "Chess training")
        self.assertFalse(status["ok"])
        self.assertEqual([p["step"] for p in status["problems"]], ["Chess King readout"])
        self.apply({"ok": False, "error": "fetchTask timeout 98/57/-1"})
        self.assertEqual(len(self.fake.added), 1)
        self.assertEqual(self.logged[-1], "health: 1 problem(s): Chess King readout; warning item already")

    def test_clean_run_adds_nothing_and_logs_the_readout(self):
        status = self.apply(ck_result([solve(970306, 1)], {"98/57": "Topic C › Level 3"}))
        self.assertEqual(self.fake.added, [])
        self.assertTrue(status["ok"])
        self.assertEqual(self.logged[-1], "health: ok")
        attempts = cd.load_json(self.path("ck_attempts.json"), None)
        self.assertEqual(attempts["seen"], {"98/57": [970301, 970306], **{key: [] for key in ect_counts()}})
        self.assertEqual([(a["task_id"], a["day"], a["theme"]) for a in attempts["attempts"]], [(970306, "2026-12-01", "Topic C › Level 3")])

    def test_apply_writes_a_card_from_the_newly_tracked_miss(self):
        self.board.put("deck", [{"id": "external:ck-98-970306"}], {})
        task = {"fen": MADE_UP_FEN, "line": ["Rd8#"]}
        status = self.apply(ck_result([solve(970306, 0.65, task=task)], {"98/57": "Topic C › Level 3"}))
        self.assertEqual(json.loads(self.deck.read_bytes()), {
            "id": "ck-98-970306", "label": "Chess King · Topic C › Level 3", "moves": ["Rd8#"], "solve_fen": MADE_UP_FEN,
        })
        self.assertIn("ck-deck: 1 written (1 new), 1 on the board", self.logged)
        self.assertTrue(status["ok"])

    def test_failed_deck_replace_still_fills_the_horizon_and_adds_a_health_item(self):
        self.fake.rows = [row for row in self.fake.rows if row["date"] != "2026-12-04"]
        replace = os.replace

        def fail_deck_replace(src, dst):
            if dst == cd.EXTERNAL_CARDS_PATH:
                raise OSError("made-up write failure")
            return replace(src, dst)

        task = {"fen": MADE_UP_FEN, "line": ["Rd8#"]}
        with mock.patch.object(cd.os, "replace", fail_deck_replace):
            status = self.apply(ck_result([solve(970306, 0.65, task=task)]))
        failed = "ck-deck: failed (made-up write failure)"
        self.assertEqual(self.logged[-3:], [failed, "fill: added 1 items for 2026-12-04",
                                            "health: 1 problem(s): Chess King deck; warning item add"])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], "2026-12-01")
        self.assertEqual(cd.load_json(cd.CK_MISSES_PATH, [])[0]["id"], "ck-98-970306")
        self.assertEqual([(day, title) for day, title, _ in self.fake.added],
                         [("2026-12-04", "Rapid game 1"), ("2026-12-02", "⚠️ Overnight close problem: Chess King deck")])
        self.assertEqual([(p["step"], p["line"]) for p in status["problems"]], [("Chess King deck", failed)])
        self.assertIn("rerun ck-deck", self.fake.added[-1][2])

    def test_malformed_deck_is_preserved_while_apply_fills_and_reports_the_problem(self):
        self.fake.rows = [row for row in self.fake.rows if row["date"] != "2026-12-04"]
        self.deck.write_bytes(b"not json\n")
        status = self.apply(ck_result([]))
        failed = "ck-deck: failed (Expecting value: line 1 column 1 (char 0))"
        self.assertIn(failed, self.logged)
        self.assertEqual(self.deck.read_bytes(), b"not json\n")
        self.assertEqual([(day, title) for day, title, _ in self.fake.added],
                         [("2026-12-04", "Rapid game 1"), ("2026-12-02", "⚠️ Overnight close problem: Chess King deck")])
        self.assertEqual([(p["step"], p["line"]) for p in status["problems"]], [("Chess King deck", failed)])

    def test_skipped_readout_rebuilds_from_disk_and_reports_a_missing_board_card(self):
        cd.save_json(cd.CK_MISSES_PATH, [{"id": "ck-98-970306", "fen": MADE_UP_FEN, "line": ["Rd8#"]}])
        status = self.apply({"ok": False, "error": "made-up failure"})
        self.assertEqual(json.loads(self.deck.read_bytes())["id"], "ck-98-970306")
        missing = "ck-deck: 1 written (1 new), 1 missing on the board: external:ck-98-970306"
        self.assertIn(missing, self.logged)
        self.assertIn(("Chess King deck", missing), [(p["step"], p["line"]) for p in status["problems"]])
        self.assertIn("external:ck-98-970306", self.fake.added[-1][2])

    def test_apply_dry_run_previews_the_new_miss_without_saving_it(self):
        task = {"fen": MADE_UP_FEN, "line": ["Rd8#"]}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.apply(ck_result([solve(970306, 0.65, task=task)]), dry_run=True)
        self.assertIn("ck-deck: would write 1 cards (1 new)", output.getvalue().splitlines())
        self.assertFalse(os.path.exists(cd.CK_MISSES_PATH))
        self.assertEqual(list(self.deck.parent.iterdir()), [])
        self.assertEqual(self.logged, [])
        self.assertEqual(self.board.calls, [])

    def test_misses_command_writes_the_backfilled_card(self):
        result_path = self.path("backfill.json")
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": {"98/57": {"970301": 0.5}}})
        cd.save_json(result_path, {"ok": True, "misses": [
            {"id": 970301, "course": 98, "lesson": 57, "task": {"fen": MADE_UP_FEN, "line": ["Rd8#"]}},
        ]})
        self.board.put("deck", [{"id": "external:ck-98-970301"}], {})
        with mock.patch.object(sys, "argv", ["close_day.py", "misses", result_path]):
            args = cd.parse_args()
            cd.COMMANDS[args.command](args)
        self.assertEqual(self.logged, ["misses: 1 imported, 0 could not be fetched, 1 in ck_misses.json",
                                       "ck-deck: 1 written (1 new), 1 on the board"])
        self.assertEqual(json.loads(self.deck.read_bytes()), {
            "id": "ck-98-970301", "label": "Chess King", "solve_fen": MADE_UP_FEN, "moves": ["Rd8#"],
        })

    def test_misses_command_keeps_the_import_and_logs_a_deck_write_failure(self):
        result_path = self.path("backfill.json")
        cd.save_json(result_path, {"ok": True, "misses": [
            {"id": 970302, "course": 98, "lesson": 57, "task": {"fen": MADE_UP_FEN, "line": ["Rd8#"]}},
        ]})
        with mock.patch.object(cd, "write_ck_deck", side_effect=OSError("made-up write failure")):
            cd.import_misses(argparse.Namespace(json=result_path))
        self.assertEqual(self.logged, ["misses: 1 imported, 0 could not be fetched, 1 in ck_misses.json",
                                      "ck-deck: failed (made-up write failure)"])
        self.assertEqual(cd.load_json(cd.CK_MISSES_PATH, [])[0]["id"], "ck-98-970302")

    def test_dry_run_writes_nothing(self):
        self.apply({"ok": False, "error": "fetchTask timeout 98/57/-1"}, dry_run=True)
        self.assertEqual(self.fake.added, [])
        self.assertFalse(os.path.exists(self.path("batch_health.json")))
        self.assertFalse(os.path.exists(self.path("study_log.json")))
        self.assertFalse(os.path.exists(self.path("slots.json")))
        self.assertEqual({command for command, _ in self.fake.commands}, {"show"})

    def test_a_signed_out_readout_is_not_folded_and_asks_to_sign_in(self):
        self.fake.rows.append(
            {"id": "ck", "date": "2026-12-01", "completed": False, "title": "Chess King: Mixed defense 10 tasks (30~40)", "notes": "steps", "created": "2026-11-30T00:00:00.000Z", "list": "Chess King"}
        )
        with open(self.path("snapshot.json"), "rb") as f:
            before = f.read()
        status = self.apply({"ok": False, "reason": "signed out", "error": "signed out: isFullCourseAccess is false on course 24, 98"})
        added = [(title, notes) for _, title, notes in self.fake.added]
        self.assertEqual([title for title, _ in added], ["⚠️ Overnight close problem: Chess King signed out"])
        self.assertIn("· Chess King signed out: Sign in to Chess King in your browser, then rerun the overnight close", added[0][1].replace("\\n", "\n"))
        self.assertEqual([p["step"] for p in status["problems"]], ["Chess King signed out"])
        with open(self.path("snapshot.json"), "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(os.path.exists(self.path("ck_attempts.json")))
        ck = next(row for row in self.fake.rows if row["id"] == "ck")
        self.assertEqual((ck["date"], ck["title"], ck["notes"], ck["completed"]), ("2026-12-01", "Chess King: Mixed defense 10 tasks (30~40)", "steps", False))
        self.assertIn("ck: skipped (snippet failed: signed out: isFullCourseAccess is false on course 24, 98), Chess King items neither checked nor moved", self.logged)

    def test_a_readout_with_pool_counts_is_folded_into_the_snapshot(self):
        chapters = {"15": {}, "41": {"30": 25}}
        result = dict(ck_result([solve(970306, 1)], {"98/57": "Topic C › Level 3"}),
                      pool={"new": {"30": 25, "40": 0}, "lessons": 52, "chapters": chapters})
        self.apply(result)
        snapshot = cd.load_json(self.path("snapshot.json"), None)
        # The readout ran at 03:12 KST on 12/2 (18:12 UTC on 12/1), so its local day is 12/2.
        self.assertEqual(snapshot["pool"], {"at": "2026-12-01T18:12:00.000Z", "day": "2026-12-02",
                                           "new": {"30": 25, "40": 0}, "lessons": 52, "chapters": chapters})
        self.assertIn("ck-pool: New tasks by difficulty in 52 lesson(s): 30~40 25 · 40~50 0", self.logged)
        older = dict(result, pool={"new": {"30": 25}, "lessons": 52})
        self.assertNotIn("chapters", cd.pool_record(older, ZONE, snapshot["pool"]))
        status = self.apply(dict(ck_result([]), pool=None, poolError="pool count stopped after 25 s"))
        self.assertIsNone(cd.load_json(self.path("snapshot.json"), None)["pool"])
        self.assertIn("ck-pool: no New-task counts in the readout (pool count stopped after 25 s)", self.logged)
        self.assertEqual([p["step"] for p in status["problems"]], ["Chess King mixed pool readout"])

    def test_a_readout_with_no_topic_chapter_keeps_its_empty_chapters(self):
        # Topic counts were read and no chapter had a leaf: the empty dict stays, so the planner reads both topics as dry.
        result = dict(ck_result([]), pool={"new": {"30": 25}, "lessons": 52, "chapters": {}})
        self.assertEqual(cd.pool_record(result, ZONE), {"at": "2026-12-01T18:12:00.000Z", "day": "2026-12-02",
                                                        "new": {"30": 25}, "lessons": 52, "chapters": {}})

    def test_paused_items_get_no_result_and_raise_no_health_problem(self):
        threat = {"name": "Threat quiz x10", "body": "@threat_quiz", "category": "puzzles"}
        template = [{"name": "Rapid game 1", "body": "@game", "category": "games"}, {"name": "Mistake review", "body": "@mistake_deck", "category": "puzzles"}]
        cd.save_json(self.path("plan.json"), dict(PLAN, horizon_days=2, templates={"weekday": template, "saturday": template, "sunday": template}, paused_slots=[threat]))
        notes = "q\n\n[Paused · 12/1] moving to the Chess Coach Board"
        self.fake.rows.append(
            {"id": "p1", "date": "2026-12-01", "completed": True, "title": "Threat quiz x10", "notes": notes, "created": "2026-11-30T00:00:00.000Z", "list": "Puzzles"}
        )
        status = self.apply(ck_result([solve(970306, 1)]))
        paused = next(row for row in self.fake.rows if row["id"] == "p1")
        self.assertEqual((paused["notes"], paused["completed"]), (notes, True))
        self.assertTrue(status["ok"])
        self.assertEqual(self.fake.added, [])
        self.assertIn("puzzles: 2026-12-01..2026-12-01 checked (no items)", self.logged)
        self.assertEqual(cd.load_json(self.path("study_log.json"), None), [])

    def test_leftover_attack_solves_become_one_completed_extra_round_and_a_rerun_adds_none(self):
        # Closing creates one reminder for ten leftover solves and its ID survives a second close.
        solves = [{"course": 24, "lesson": 900 + k, "chapter": 90, "id": 980000 + k, "progress": 1, "points": 61 + 2 * k, "line": None} for k in range(10)]
        chess_king = lambda: [row for row in self.fake.rows if row["list"] == "Chess King"]
        title = "Chess King: Attack 10 tasks (king defenders 60~80)"
        result = ck_result(solves)
        self.apply(result, dry_run=True)
        self.assertEqual(chess_king(), [])
        self.apply(result)
        self.assertEqual([(row["date"], row["title"], row["completed"]) for row in chess_king()],
                         [("2026-12-01", title, True)])
        self.assertTrue(chess_king()[0]["notes"].startswith("Elementary Chess Tactics 1 → Test → Chapter 5"))
        self.assertIn("ck: 1 extra round(s) for 10 solve(s) beyond the plan", self.logged)
        self.assertEqual(cd.load_json(cd.STUDY_LOG_PATH, None), [
            {"item_id": chess_king()[0]["id"], "day": "2026-12-01", "kind": "ck", "title": title, "url": None, "principles": []},
        ])
        self.assertEqual([line for line in self.logged if line.startswith("study:")], ["study: 1 new, 0 updated"])
        self.apply(result)
        self.assertEqual(len(chess_king()), 1)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900 + k, "theme": None, "task_id": 980000 + k, "progress": 1,
             "band": [60, 80], "at": result["at"], "points": 61 + 2 * k, "item_id": chess_king()[0]["id"]}
            for k in range(10)
        ])

    def test_planned_and_extra_rounds_are_logged_in_order_and_skipped_the_next_night(self):
        planned = "Chess King: Attack 2 tasks"
        extra = "Chess King: Attack 2 tasks (king defenders 60~70)"
        self.fake.rows.append(dict(item("planned", planned), list="Chess King"))
        self.apply(ck_result(ExtraRoundTest.pointed(90, 4)))
        entries = cd.load_json(cd.STUDY_LOG_PATH, None)

        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.apply(dict(ck_result([]), at="2026-12-02T18:12:00.000Z"), today="2026-12-03")
        self.assertEqual([line for line in output.getvalue().splitlines() if line.startswith(("study +", "study ~"))], [])
        self.assertEqual([line for line in self.logged if line.startswith("study:")],
                         ["study: 2 new, 0 updated", "study: nothing new"])
        self.assertEqual(cd.load_json(cd.STUDY_LOG_PATH, None), entries)
        self.assertEqual([(entry["day"], entry["kind"], entry["title"]) for entry in entries],
                         [("2026-12-01", "ck", planned), ("2026-12-01", "ck", extra)])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            cd.backfill_study(argparse.Namespace(day=["2026-12-01"], kind=["ck"], dry_run=True))
        self.assertEqual(output.getvalue().splitlines(), ["study: nothing new"])

    def test_extra_round_failure_stops_before_the_study_log_is_saved(self):
        with mock.patch.object(cd, "add_completed", side_effect=RuntimeError("made-up completion failure")):
            with self.assertRaisesRegex(RuntimeError, "made-up completion failure"):
                self.apply(ck_result(ExtraRoundTest.pointed(90, 2)))
        self.assertFalse(os.path.exists(cd.STUDY_LOG_PATH))

    def test_crash_still_leaves_a_warning_item(self):
        with mock.patch.object(cd, "check_games", mock.Mock(side_effect=RuntimeError("made-up crash"))):
            with self.assertRaises(RuntimeError):
                self.apply({"ok": False, "error": "x"})
        self.assertEqual([title for _, title, _ in self.fake.added], ["⚠️ Overnight close problem: Close script error"])

    def test_every_call_reads_all_six_lists(self):
        self.apply(ck_result([solve(970306, 1)]))
        reads = [names for command, names in self.fake.commands if command == "show"]
        self.assertTrue(reads)
        self.assertTrue(all(names == tuple(LISTS.values()) for names in reads))

    def test_the_fill_routes_each_slot_by_category_and_records_its_slot_index(self):
        template = [
            {"name": "Rapid game 1", "body": "@game", "category": "games"},
            {"name": "Mistake review", "body": "@mistake_deck", "category": "puzzles"},
            {"name": "Safety check x10", "body": "@safety_check", "category": "puzzles"},
            {"name": "Chess King 10 tasks ①", "body": "@ck", "category": "chess_king"},
            {"name": "Weekly check", "body": "look back"},
        ]
        cd.save_json(self.path("plan.json"), dict(PLAN, horizon_days=3, templates={"weekday": template, "saturday": template, "sunday": template}))
        self.apply(ck_result([solve(970306, 1)]))
        added = [row for row in self.fake.rows if row["date"] == "2026-12-05" and row["id"].startswith("new")]
        self.assertEqual(
            [(row["title"], row["list"]) for row in added],
            [
                ("Rapid game 1", "Games"),
                ("Mistake review", "Puzzles"),
                ("Safety check x10", "Puzzles"),
                ("Chess King 10 tasks ①", "Chess King"),
                ("Weekly check", "Chess training"),
            ],
        )
        slots = cd.load_json(self.path("slots.json"), None)
        self.assertEqual([slots[row["id"]] for row in added], [0, 1, 2, 3, 4])

    def test_a_missing_list_stops_the_run_before_anything_is_written(self):
        self.fake.lists.discard("Puzzles")
        before = json.dumps(self.fake.rows, sort_keys=True)
        with self.assertRaises(RuntimeError):
            self.apply(ck_result([solve(970306, 1)]))
        self.assertEqual(json.dumps(self.fake.rows, sort_keys=True), before)
        self.assertEqual(self.fake.added, [])
        self.assertFalse(os.path.exists(self.path("slots.json")))
        self.assertEqual({command for command, _ in self.fake.commands}, {"show"})

    def test_adding_to_a_missing_list_writes_no_rows_and_no_slots(self):
        self.fake.lists.discard("Chess King")
        rows = [("2026-12-03", "Chess King 10 tasks ①", "c", "Chess King", 0), ("2026-12-03", "Rapid game 1", "g", "Games", 1)]
        with self.assertRaises(RuntimeError):
            add_days.add_items(PLAN, rows)
        self.assertEqual(self.fake.added, [])
        self.assertFalse(os.path.exists(self.path("slots.json")))


class DoneAheadCloseTestCase(FakeCloseTestCase):
    TODAY = datetime.date(2026, 12, 5)
    STAMP = "2026-12-04T22:00:00+09:00"

    def close(self, today=TODAY, dry_run=False, solves=(), ranges=(), readout_day=None):
        path = self.path("ck_result.json")
        result = dict(self.result_fn(list(solves)), at=f"{readout_day or today}T03:05:00+09:00", ranges=list(ranges))
        add_days.save_json(path, result)
        return cd.close(argparse.Namespace(ck=path, dry_run=dry_run), today, self.plan, cd.settings(self.plan))

    def layout(self):
        return sorted((row["date"], row["id"], row["title"], row["notes"], row["completed"], row["list"])
                      for row in self.fake.rows)


class CKNowTest(DoneAheadCloseTestCase):
    def setUp(self):
        super().setUp()
        self.plan = dict(PLAN, horizon_days=2)
        cd.save_json(cd.PLAN_PATH, self.plan)
        self.path_ck = self.path("reported solves.json")
        Path(self.path("ingest.lock")).touch()

    def readout(self, solves, at="2026-12-01T12:00:00+09:00", themes=None):
        cd.save_json(self.path_ck, dict(self.result_fn(solves, themes), at=at))

    def ck_now(self, time="12:30", day=DAY, dry_run=False):
        moment = datetime.datetime.fromisoformat(f"{day}T{time}:00+09:00")
        argv = ["close_day.py", "ck-now", "--ck", os.path.relpath(self.path_ck)]
        if dry_run:
            argv.append("--dry-run")
        with mock.patch.object(cd.datetime, "datetime", wraps=datetime.datetime) as clock, mock.patch.object(sys, "argv", argv):
            clock.now.return_value = moment
            args = cd.parse_args()
            cd.COMMANDS[args.command](args)

    def files(self):
        return {p: p.read_bytes() for p in Path(self.tmp).rglob("*") if p.is_file()}

    def test_mate_solves_are_reserved_from_all_rounds(self):
        rounds = [item("mixed", "Chess King: Mixed defense 10 tasks", completed=True),
                  item("attack", "Chess King: Attack 1 tasks"),
                  item("placeholder", "Chess King 1 tasks ①", day=TODAY)]
        solves = [solve(701, 1, course=c, lesson=l) for c, l in [(42, 91), (104, 7), (9, 6)]]
        snapshot, ops, credits, extras = {"lessons": {"42/91": {}}}, {}, {}, []
        report, ahead = cd.check_chess_king(self.plan, mate_result(solves), snapshot, rounds, ops, TODAY, CONFIG,
                                             extras=extras, credits=credits)
        self.assertEqual(snapshot["lessons"], {"42/91": {"701": 1}, "104/7": {"701": 1}, "9/6": {"701": 1}})
        self.assertEqual(set(ops), {"mixed"})
        self.assertIn(cd.NOTHING_FOUND, rounds[0]["notes"])
        self.assertEqual((credits, extras, ahead["openings"]), ({}, [], []))
        self.assertIn("3 new solve(s), 0 in range positions", report[0])
        self.assertFalse(any("had no item" in line for line in report))

    def test_mate_slot_counts_only_listed_course_and_lesson_pairs(self):
        listed = solve(6, 1, course=42, lesson=85)
        unlisted = solve(5, 1, course=42, lesson=92)
        self.assertTrue(cd.is_mate_defense(listed))
        self.assertFalse(cd.is_mate_defense(unlisted))
        self.assertFalse(cd.is_mate_defense(solve(7, 1, course=98, lesson=85)))
        self.mate_item()
        for solves, count in (([unlisted], 0), ([unlisted, listed], 1)):
            with self.subTest(count=count):
                report = self.close(today=TODAY, dry_run=True, solves=solves)
                self.assertIn(f"ck-mate: 12/1 Simple Defense mate ×10 -> untouched ({count}/10 solved)", report)

    def test_course_nine_is_lessons_three_to_six_only(self):
        self.assertEqual(cd.MATE_DEFENSE_LESSONS[9], [3, 4, 5, 6])
        for lesson in (7, 8):
            self.assertFalse(cd.is_mate_defense(solve(1, 1, course=9, lesson=lesson)))

    def test_six_solves_are_partial_only_at_night(self):
        row = self.mate_item(partial_min_share=0.5)
        before = dict(row)
        self.readout([solve(i, 1, course=42, lesson=85) for i in range(6)])
        self.ck_now()
        self.assertEqual(row, before)
        self.apply(mate_result([]))
        self.assertTrue(row["completed"])
        self.assertIn("[Result · 12/1 partial · auto-checked]", row["notes"])

    def test_earlier_mate_item_gets_the_done_block(self):
        earlier = self.mate_item()
        later = dict(earlier, id="later", created="2026-11-30T13:00:00.000Z")
        self.fake.rows.insert(0, later)
        before = dict(later)
        self.readout([solve(i, 1, course=42, lesson=85) for i in range(10)])
        self.ck_now()
        self.assertTrue(earlier["completed"])
        self.assertIn("[Result · 12/1 done · auto-checked]", earlier["notes"])
        self.assertEqual(later, before)

    def test_six_midday_mate_solves_and_four_fresh_answers_finish_the_slot(self):
        row = self.mate_item()
        before = dict(row)
        midday = [solve(i, 1, course=104, lesson=3) for i in range(1, 7)]
        self.readout(midday, themes={"104/3": "Second topic"})
        self.ck_now()
        self.assertEqual(row, before)
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual([(a["day"], a["task_id"], a["item_id"]) for a in attempts],
                         [(str(DAY), i, "mate") for i in range(1, 7)])
        later = [dict(solve(i, 0.5, ["Rd8#"], course=42, lesson=85), explained=f"answer {i}") for i in range(1, 5)]
        self.apply(mate_result(midday + later, {"42/85": "First topic"}))
        self.assertTrue(row["completed"])
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> done (10/10 solved)", self.logged)
        self.assertEqual(row["notes"].splitlines()[3:], [
            "10 solved · First topic ×4 · Second topic ×6", "clean 6/10 · average score 0.80 (max 1.0)",
            *[f"missed id {i} (0.50) answer: answer {i}" for i in range(1, 5)]])

    def test_midday_mate_completion_is_already_settled_at_night(self):
        row = self.mate_item(slot_name="Mate defense ×10", aliases=["Simple Defense mate ×10"])
        solves = [solve(i, 1, course=42, lesson=85) for i in range(12)]
        self.readout(solves)
        self.ck_now()
        self.assertTrue(row["completed"])
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> done (12/10 solved)", self.logged)
        before = dict(row)
        self.fake.commands.clear()
        report = self.close(today=TODAY, solves=solves)
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> already (12/10 solved)", report)
        self.assertEqual(row, before)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])

    def test_mate_solves_without_an_item_are_logged_without_credit(self):
        self.mate_item(day=TODAY)
        self.readout([solve(i, 1, course=9, lesson=4) for i in (11, 12)])
        self.ck_now()
        self.assertIn("ck-mate: 2 solve(s) on 12/1, no item", self.logged)
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual([(a["task_id"], a["item_id"]) for a in attempts], [(11, None), (12, None)])

    def test_close_without_mate_items_or_solves_has_no_mate_report(self):
        self.mate_item(day=TODAY)
        self.apply(mate_result([]))
        self.assertFalse(any(line.startswith("ck-mate") for line in self.logged))

    def test_paused_mate_item_is_skipped(self):
        row = self.mate_item(notes="[Paused · 12/1]")
        self.readout([solve(i, 1, course=42, lesson=85) for i in range(10)])
        self.ck_now()
        self.assertEqual((row["notes"], row["completed"]), ("[Paused · 12/1]", False))
        self.assertIn("ck-mate: 10 solve(s) on 12/1, no item", self.logged)

    def test_old_defense_attempts_leave_a_converted_round_untouched_on_its_day(self):
        notes = cd.with_block(PlannedRounds.ALL_INSTRUCTION, "[Why this round · week of 11/30 · top-up 7]\nWhy: test")
        row = dict(item("converted", PlannedRounds.ALL, notes=notes), list="Chess King")
        self.fake.rows.append(row.copy())
        lessons = {key: {} for key in ect_counts()}
        lessons["98/57"] = {str(n): 1 for n in range(8)}
        attempts = [dict(day="2026-11-27", course=98, lesson=57, task_id=n, item_id=row["id"], progress=1,
                         band=[30, 40]) for n in range(8)]
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": lessons})
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": cd.lesson_ids(lessons), "attempts": attempts})
        self.readout([])
        self.ck_now()
        self.assertIn(row, self.fake.rows)
        self.assertTrue(any(line.startswith("ck: 1 past item(s) checked (1 untouched)") for line in self.logged))
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], attempts)

    def test_course_26_tags_partial_finished_and_solved_ahead_rounds(self):
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"lessons": {key: {} for key in ect_counts()}})
        due = dict(item("due", PlannedRounds.ALL, notes=PlannedRounds.ALL_INSTRUCTION), list="Chess King")
        ahead = dict(item("ahead", PlannedRounds.ALL, TODAY, notes=PlannedRounds.ALL_INSTRUCTION), list="Chess King")
        self.fake.rows.extend([due, ahead])
        solves = [solve(i, 1, course=26, lesson=3) for i in range(1, 21)]
        self.readout(solves[:1])
        cd.save_json(self.path_ck, dict(cd.load_json(self.path_ck, None), allAttack=ect_counts(1)))
        self.ck_now()
        self.assertEqual(due["title"], "Chess King: Attack ECT 2 9 tasks (left)")
        self.assertTrue(cd.is_all_attack(due, CONFIG))
        first, = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual((first["item_id"], first["family"]), ("due", "attack_all"))

        self.readout(solves[1:])
        cd.save_json(self.path_ck, dict(cd.load_json(self.path_ck, None), allAttack=ect_counts(20)))
        self.ck_now()
        self.assertTrue(due["completed"] and ahead["completed"])
        self.assertIn("[Result · 12/1 auto-checked]", due["notes"])
        self.assertIn("[Result · 12/1 solved ahead]", ahead["notes"])
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual([(a["course"], a["item_id"], a["family"]) for a in attempts],
                         [(26, "due", "attack_all")] * 10 + [(26, "ahead", "attack_all")] * 10)

    def test_ck_now_absorbs_course_26_baseline_solves_without_an_extra(self):
        solves = [solve(11, 0.8, course=26, lesson=3), solve(12, 1, course=26, lesson=2)]
        self.readout(solves)
        counts = dict(ect_counts(1), **{"26/2": 1})
        cd.save_json(self.path_ck, dict(cd.load_json(self.path_ck, None), allAttack=counts))
        before = self.layout()
        self.ck_now()
        self.assertEqual(self.layout(), before)
        self.assertEqual(self.fake.added, [])
        self.assertFalse(any("extra round(s)" in line for line in self.logged))
        self.assertIn("ck-attack: absorbed 2 baseline solve(s)", self.logged)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [])
        lessons = cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]
        self.assertEqual(cd.all_attack_lessons(lessons), {**dict.fromkeys(counts, {}), "26/3": {"11": 0.8}, "26/2": {"12": 1}})

    def test_ck_now_empty_course_26_baseline_then_a_separate_extra(self):
        self.readout([])
        self.ck_now()
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["seen"]["26/3"], [])
        fresh = [dict(solve(i, 1, course=26, lesson=3), chapter=69, points=55) for i in (1, 2)]
        self.readout(fresh + ExtraRoundTest.pointed(90, 1))
        cd.save_json(self.path_ck, dict(cd.load_json(self.path_ck, None), allAttack=ect_counts(2)))
        self.ck_now()
        extras = {r["id"]: r for r in self.fake.rows if r["list"] == "Chess King" and r["completed"]}
        self.assertEqual(len(extras), 2)
        for a in cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]:
            extra = extras[a["item_id"]]
            if a["course"] == 26:
                self.assertEqual(extra["title"], "Chess King: Attack ECT 2 2 tasks (all topics 50~60)")
                self.assertEqual((a["band"], a["family"]), ([50, 60], "attack_all"))
            else:
                self.assertNotIn("family", a)
                self.assertIn("king defenders", extra["title"])

    def test_ck_now_saves_the_created_extra_id_with_each_attempt(self):
        # The midday readout creates a completed extra and both attempts are saved with its assigned ID.
        at = "2026-12-01T03:10:00.000Z"
        self.readout(ExtraRoundTest.pointed(90, 2, points=69), at=at)
        self.ck_now()
        extra, = [row for row in self.fake.rows if row["list"] == "Chess King" and row["completed"]]
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900 + k, "theme": None, "task_id": 1 + k, "progress": 1,
             "band": [60, 70], "at": at, "points": 69 + k, "item_id": extra["id"]}
            for k in range(2)
        ])

    def test_ck_now_replaces_attack_counts_and_keeps_partial_results_on_error(self):
        at = "2026-12-01T12:00:00+09:00"
        previous = {"95": {"chapter": 90, "solved": 0, "total": 3, "new": {"30": 3}}}
        result = dict(ck_result([]), at=at, attackPool={"chapters": [90], "lessons": previous})
        cd.save_json(self.path_ck, result)
        self.ck_now()
        lessons = {"95": dict(previous["95"], solved=1, new=None), "96": {"chapter": 90, "solved": 1, "total": 2, "new": {"30": 1}}}
        error = "fetchTask timeout 24/95/-1"
        cd.save_json(self.path_ck, dict(result, pool=None, poolError="pool count stopped after 25 s",
                                       attackPool={"chapters": [90], "lessons": lessons}, attackPoolError=error))
        self.logged.clear()
        self.ck_now()
        self.assertEqual(cd.load_json(cd.CK_SNAPSHOT_PATH, {})["pool"], {"attack": {
            "at": at, "day": "2026-12-01", "lessons": lessons, "error": error,
            "chapters": {"90": {"new": {"30": 1}, "lessons": 2, "unscanned": 1}},
        }})
        self.assertEqual([line for line in self.logged if line.startswith("ck-pool:")], [
            "ck-pool: no New-task counts in the readout (pool count stopped after 25 s)",
            "ck-pool: no attack counts in the readout (fetchTask timeout 24/95/-1)",
        ])

    def test_command_uses_the_default_readout_and_refuses_a_today_override(self):
        with mock.patch.object(sys, "argv", ["close_day.py", "ck-now"]):
            args = cd.parse_args()
        self.assertEqual((args.ck, args.dry_run), (cd.CK_RESULT_PATH, False))
        with mock.patch.object(sys, "argv", ["close_day.py", "ck-now", "--dry-run", "--today", str(DAY)]), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            cd.parse_args()
        self.assertEqual(raised.exception.code, 2)

    def scheduled_rounds(self):
        self.fake.rows.extend([
            dict(item("due", "Chess King: Mixed defense 2 tasks", notes="First"), list="Chess King"),
            dict(item("ahead", "Chess King: Mixed defense 2 tasks", TODAY, notes="Second"), list="Chess King"),
            dict(item("later", "Chess King: Next round", TODAY + datetime.timedelta(days=1), notes="Third"), list="Chess King"),
        ])
        miss = {"fen": MADE_UP_FEN, "line": ["Rd2"]}
        solves = [solve(101, 0.65, miss["line"], miss)] + [solve(k, 1) for k in (102, 103, 104)]
        self.readout(solves)
        return solves

    def test_midday_finishes_due_and_ahead_rounds_and_refills_the_opening(self):
        self.scheduled_rounds()
        self.ck_now()
        self.assertEqual([row for row in self.layout() if row[-1] == "Chess King"], [
            ("2026-12-01", "ahead", "Chess King: Mixed defense 2 tasks",
             "Second\n\n[Result · 12/1 solved ahead]\nclean 2/2 · average score 1.00 (max 1.0)", True, "Chess King"),
            ("2026-12-01", "due", "Chess King: Mixed defense 2 tasks",
             "First\n\n[Result · 12/1 auto-checked]\nclean 1/2 · average score 0.82 (max 1.0)\nhalf right id 101 (0.65)", True, "Chess King"),
            ("2026-12-02", "new7", "Chess King: Next round", "Third", False, "Chess King"),
            ("2026-12-03", "later", "Chess King 10 tasks ①", "c", False, "Chess King"),
        ])
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show", "update", "add"])
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 1 round(s) forward", self.logged)
        self.assertFalse(Path(cd.SLOTS_PATH).exists())

    def test_leaves_other_work_and_current_undone_rounds_in_place(self):
        self.scheduled_rounds()
        self.fake.rows = [r for r in self.fake.rows if r["id"] != "g4"]
        earlier = DAY - datetime.timedelta(days=1)
        self.fake.rows.extend([
            item("old", "Old recap", earlier),
            dict(item("p", "Threat quiz x10"), list="Puzzles"),
            dict(item("video", "Video: waiting", earlier), list="Videos"),
            dict(item("lesson", "Lesson: later", TODAY, completed=True), list="Study", completed_at="2026-12-01T11:00:00+09:00"),
            dict(item("open", "Chess King: Attack 3 tasks"), list="Chess King"),
        ])
        before = {r["id"]: r.copy() for r in self.fake.rows if r["id"] not in ("due", "ahead", "later")}
        days = {r["date"] for r in self.fake.rows}
        protected = [Path(cd.SLOTS_PATH), Path(cd.STUDY_LOG_PATH), Path(cd.HEALTH_PATH)]
        for path in protected:
            path.write_text('{"untouched": 5}\n')
        with contextlib.ExitStack() as stack:
            for name in ("check_puzzles", "check_games", "move_done_ahead", "settle_undone", "backup_deletions",
                         "prune_slots", "log_study", "fill_horizon", "report_health", "import_misses"):
                stack.enter_context(mock.patch.object(cd, name, side_effect=AssertionError(name)))
            self.ck_now()
        self.assertEqual({r["id"]: r for r in self.fake.rows if r["id"] in before}, before)
        self.assertEqual({r["date"] for r in self.fake.rows}, days)
        self.assertTrue(all(path.read_text() == '{"untouched": 5}\n' for path in protected))
        self.assertEqual(cd.load_json(cd.STATE_PATH, None), {"closed_through": "2026-11-30", "carry": {"ck": []}})

    def test_nightly_close_finds_the_solves_attempts_and_miss_already_folded(self):
        solves = self.scheduled_rounds()
        self.ck_now()
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual([(a["task_id"], a["day"]) for a in tracker["attempts"]], [(s["id"], str(DAY)) for s in solves])
        self.assertEqual([m["id"] for m in cd.load_json(cd.CK_MISSES_PATH, None)], ["ck-98-101"])
        self.assertEqual(json.loads(self.deck.read_text())["id"], "ck-98-101")
        before = self.layout()
        self.fake.commands.clear()
        lines = self.close(today=TODAY, solves=solves)
        self.assertTrue(any(" 0 new solve(s), " in line for line in lines))
        self.assertIn("ck-log: 0 attempt(s) logged, 0 miss(es) saved", lines)
        self.assertEqual(self.layout(), before)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])

    def test_ticked_partial_round_takes_its_remaining_solves_before_the_planned_round(self):
        # Counting progress as a result gave A nothing and let E finish done early.
        title = "Chess King: Mixed defense 10 tasks"
        left = "Chess King: Mixed defense 4 tasks (left)"
        progress = "link\n\n[Progress · 11/30] 6/10 solved"
        rounds = [dict(row, list="Chess King") for row in (
            item("A", left, completed=True, notes=progress),
            item("B", title, completed=True),
            item("C", title, completed=True),
            item("E", title, TODAY),
        )]
        self.fake.rows.extend(rounds)
        self.readout([dict(solve(n, 1, lesson=12), chapter=11) for n in range(101, 131)])
        self.ck_now()
        for row, size, notes in zip(rounds[:3], (4, 10, 10), (progress, "link", "link")):
            self.assertTrue(row["completed"], row["id"])
            self.assertEqual(row["notes"], notes + f"\n\n[Result · 12/1 auto-checked]\nclean {size}/{size} · average score 1.00 (max 1.0)")
        ahead = rounds[3]
        self.assertEqual((ahead["date"], ahead["title"], ahead["completed"]), (str(TODAY), left, False))
        self.assertIn("[Solved ahead · 12/1] 6/10 solved", ahead["notes"])
        self.assertIn("ck: 3 past item(s) checked (3 ticked); 30 new solve(s), 0 in range positions", self.logged)
        self.assertIn("ck-ahead: 0 done early, 1 partial, pulled 0 round(s) forward", self.logged)

    def test_evening_solves_finish_a_round_left_partial_at_midday(self):
        due = dict(item("partial", "Chess King: Mixed defense 3 tasks"), list="Chess King")
        self.fake.rows.append(due)
        solves = [solve(n, 1) for n in (11, 12, 13)]
        self.readout(solves[:1])
        self.ck_now()
        self.assertEqual((due["date"], due["completed"], due["title"]), (str(DAY), False, "Chess King: Mixed defense 2 tasks (left)"))
        partial = due["notes"]
        self.assertIn("[Progress · 12/1] 1/3 solved", partial)
        lines = self.close(today=TODAY, solves=solves)
        self.assertIn("ck-log: 2 attempt(s) logged, 0 miss(es) saved", lines)
        self.assertEqual((due["date"], due["completed"]), (str(DAY), True))
        self.assertEqual(due["notes"], partial + "\n\n[Result · 12/1 auto-checked]\nclean 2/2 · average score 1.00 (max 1.0)")

    def test_dry_run_previews_the_apply_and_leaves_all_files_and_items_alone(self):
        self.scheduled_rounds()
        files, before = self.files(), self.layout()
        with contextlib.redirect_stdout(io.StringIO()) as dry:
            self.ck_now(dry_run=True)
        self.assertEqual((self.files(), self.layout()), (files, before))
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        with contextlib.redirect_stdout(io.StringIO()) as applied:
            self.ck_now()
        expected = applied.getvalue().splitlines() + self.logged
        self.assertIn("update ", dry.getvalue())
        self.assertIn("add 2026-12-02 | Chess King: Next round", dry.getvalue())
        self.assertEqual(dry.getvalue().splitlines()[:-1], expected[:-1])
        self.assertEqual(dry.getvalue().splitlines()[-1], "ck-deck: would write 1 cards (1 new)")
        self.assertTrue(expected[-1].startswith("ck-deck: 1 written (1 new)"))

    def test_identical_second_readout_makes_no_reminders_write(self):
        self.scheduled_rounds()
        self.ck_now()
        self.fake.commands.clear()
        self.logged.clear()
        self.ck_now()
        self.assertTrue(any(" 0 new solve(s), " in line for line in self.logged))
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])

    def test_second_read_protects_an_edited_ahead_round_and_a_new_same_title_item(self):
        solves = self.scheduled_rounds()
        self.readout(solves + ExtraRoundTest.pointed(90, 2))
        ahead = next(r for r in self.fake.rows if r["id"] == "ahead")
        by_hand = dict(item("hand", "Chess King: Attack 2 tasks (king defenders 60~70)", notes="By hand"), list="Chess King")

        def edit(command, *names, stdin=None):
            if command == "show" and len(self.fake.commands) == 1:
                ahead["notes"] = "Changed during the close"
                self.fake.rows.append(by_hand)
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", edit):
            self.ck_now()
        self.assertEqual((ahead["date"], ahead["notes"], ahead["completed"]), (str(TODAY), "Changed during the close", False))
        self.assertIn("skipped: 1 item(s) changed during the close", self.logged)
        self.assertFalse(by_hand["completed"])
        self.assertEqual([(day, title) for day, title, _ in self.fake.added], [(str(DAY), by_hand["title"])])
        self.assertTrue(self.fake.rows[-1]["completed"])

    def test_ck_now_timeout_skips_every_write(self):
        self.scheduled_rounds()
        before, rows = self.files(), self.layout()
        with cd.ingest_lock() as held, mock.patch.object(cd, "LOCK_TIMEOUT", 0):
            self.assertTrue(held)
            self.ck_now()
        self.assertEqual(self.logged, ["ck-now: ingest lock held > 12 min (waited 0s), skipped"])
        after = self.files()
        after.pop(Path(cd.LOG_PATH))
        self.assertEqual((after, self.layout(), self.fake.commands), (before, rows, []))

    def test_ck_now_wait_crosses_close_window(self):
        start = datetime.datetime(2026, 12, 2, 2, 44, 59, tzinfo=ZONE)
        with contextlib.ExitStack() as holder, mock.patch.object(cd, "time", wraps=time) as timer, \
             mock.patch.object(cd.datetime, "datetime", wraps=datetime.datetime) as clock:
            self.assertTrue(holder.enter_context(cd.ingest_lock()))
            timer.sleep.side_effect = lambda seconds: holder.close()
            clock.now.side_effect = [start, start + datetime.timedelta(seconds=1)]
            with self.assertRaises(SystemExit) as raised:
                cd.ck_now(argparse.Namespace(dry_run=False, ck=self.path_ck))
            self.assertEqual(raised.exception.code, 1)
            self.assertEqual(self.fake.commands, [])
        with cd.ingest_lock() as available:
            self.assertTrue(available)

    def test_apply_saves_pending_carry_and_folds_before_adding_the_tail(self):
        solves = self.scheduled_rounds()
        self.readout(solves + ExtraRoundTest.pointed(90, 2))
        events, pending = [], []
        save, deck = cd.save_json, cd.ck_deck_report

        def reminders(command, *names, stdin=None):
            with cd.ingest_lock() as available:
                self.assertFalse(available)
            events.append(command)
            return self.fake.run(command, *names, stdin=stdin)

        def save_file(path, data):
            with cd.ingest_lock() as available:
                self.assertFalse(available)
            events.append(Path(path).name)
            if path == cd.STATE_PATH:
                pending.append(list(data["carry"]["ck"]))
            save(path, data)

        def report_deck(*args, **kwargs):
            events.append("deck")
            return deck(*args, **kwargs)

        with mock.patch.object(cd, "run_reminders", reminders), mock.patch.object(add_days, "run_reminders", reminders), \
             mock.patch.object(cd, "save_json", save_file), mock.patch.object(cd, "ck_deck_report", report_deck):
            self.ck_now()
        self.assertEqual(events, ["show", "show", "update", "add", "show", "update", "state.json", "snapshot.json",
                                  "ck_attempts.json", "ck_misses.json", "add", "state.json", "deck"])
        self.assertEqual(pending, [[{"name": "Chess King: Next round", "body": "Third"}], []])

    def assert_skips(self, reason, dry_run=False):
        files, before = self.files(), self.layout()
        self.fake.commands.clear()
        with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as raised:
            self.ck_now(dry_run=dry_run)
        self.assertEqual(raised.exception.code, 1)
        skip = f"ck: skipped ({reason}), Chess King items neither checked nor moved"
        self.assertEqual(output.getvalue().splitlines() if dry_run else self.logged, [skip])
        after = self.files()
        if not dry_run:
            after.pop(Path(cd.LOG_PATH))
        self.assertEqual((after, self.layout()), (files, before))
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show"])

    def test_rejects_another_calendar_days_readout(self):
        self.readout([solve(101, 1)], at="2026-12-01T18:00:00Z")
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                self.assert_skips("result taken on 2026-12-02, not 2026-12-01", dry_run)

    def test_missing_snapshot_counts_all_solves_in_preview_and_refuses_apply(self):
        self.readout([solve(970301, 1)])
        Path(cd.CK_SNAPSHOT_PATH).unlink()
        files = self.files()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.ck_now(dry_run=True)
        self.assertIn("ck: no ck_snapshot.json, dry-run treats every reported solve as new", output.getvalue().splitlines())
        self.assertIn(" 1 new solve(s), ", output.getvalue())
        self.assertEqual(self.files(), files)
        self.assert_skips("ck_snapshot.json missing")

    def test_refuses_before_any_read_during_the_window_and_runs_at_0345(self):
        with mock.patch.object(cd, "load_json", side_effect=AssertionError("file read")):
            for time in ("02:45", "03:44"):
                with self.subTest(time=time), contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as raised:
                    self.ck_now(time=time)
                self.assertEqual(raised.exception.code, 1)
                self.assertEqual(out.getvalue().splitlines(), ["ck-now: refusing because the nightly close may be running"])
        self.assertEqual(self.fake.commands, [])
        self.readout([], at="2026-12-01T03:44:00+09:00")
        self.ck_now(time="03:45")
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])

    def test_after_midnight_accepts_the_calendar_date_and_records_the_previous_training_day(self):
        self.fake.rows.append(dict(item("due", "Chess King: Mixed defense 2 tasks"), list="Chess King"))
        self.readout([solve(11, 1), solve(12, 1)], at="2026-12-01T16:00:00Z")
        self.ck_now(time="01:30", day=TODAY)
        self.assertIn("[Result · 12/1 auto-checked]", self.fake.rows[-1]["notes"])
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual([a["day"] for a in attempts], [str(DAY)] * 2)

    def same_title_extras(self, progress):
        midday, evening = [dict(ExtraRoundTest.pointed(90, 1, first=n)[0], progress=progress) for n in (11, 12)]
        self.readout([midday])
        self.ck_now()
        self.close(today=TODAY, solves=[midday, evening])
        extras = [r for r in self.fake.rows if r["list"] == "Chess King"]
        self.assertEqual([(r["date"], r["title"], r["completed"]) for r in extras],
                         [(str(DAY), "Chess King: Attack 1 tasks (king defenders 60~70)", True)] * 2)
        return [r["notes"].splitlines() for r in extras]

    def test_same_title_extras_from_midday_and_night_both_appear(self):
        midday, evening = self.same_title_extras(0.75)
        self.assertEqual((midday[-1], evening[-1]), ("half right id 11 (0.75)", "half right id 12 (0.75)"))
        self.assertFalse(any(line.startswith("clean tasks ") for line in midday + evening))

    def test_two_all_clean_batches_with_the_same_title_make_two_extras(self):
        midday, evening = self.same_title_extras(1)
        self.assertEqual(midday[:-1], evening[:-1])
        self.assertEqual((midday[-1], evening[-1]), ("clean tasks id 11 (1.00)", "clean tasks id 12 (1.00)"))

    def test_nightly_retry_recognizes_extra_notes_after_an_add_and_show_round_trip(self):
        # After a failed save the retry recovers the existing reminder ID and band even when the notes omit difficulty.
        path = self.path("plans/2026-12-07.json")
        chapter = dict(ExtraRoundTest.TABLE["90"], instruction="Practice\tthese\r tasks\\nthen score.")
        cd.save_json(path, {"chapters": {"90": chapter}})
        solves = ExtraRoundTest.pointed(90, 2)
        save = cd.save_json

        def fail_snapshot(path, data):
            if path == cd.CK_SNAPSHOT_PATH:
                raise OSError("snapshot write failed")
            save(path, data)

        with mock.patch.object(cd, "save_json", fail_snapshot), self.assertRaisesRegex(OSError, "snapshot write failed"):
            self.close(today=TODAY, solves=solves)
        extras = [r for r in self.fake.rows if r["list"] == "Chess King"]
        self.assertEqual(len(extras), 1)
        self.assertTrue(extras[0]["completed"])
        self.assertTrue(extras[0]["notes"].startswith("Practice these tasks\nthen score.\n"))
        self.fake.commands.clear()
        lines = self.close(today=TODAY, solves=solves)
        self.assertIn("ck: 0 extra round(s) for 0 solve(s) beyond the plan, 1 already there", lines)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertEqual([r for r in self.fake.rows if r["list"] == "Chess King"], extras)
        self.assertEqual(cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"], [
            {"day": str(DAY), "course": 24, "lesson": 900 + k, "theme": None, "task_id": 1 + k, "progress": 1,
             "band": [60, 70], "at": "2026-12-02T03:05:00+09:00", "points": 60 + k, "item_id": extras[0]["id"]}
            for k in range(2)
        ])


class DoneAheadTest(DoneAheadCloseTestCase):
    def setUp(self):
        super().setUp()
        template = SLOTS + [{"queue": "commute_video", "category": "videos"}]
        self.plan = dict(
            PLAN, horizon_days=6, done_ahead_streams=["commute_video"],
            markers=dict(MARKERS, done_ahead=["Done ahead"]),
            templates=dict.fromkeys(PLAN["templates"], template),
            texts=dict(PLAN["texts"], next_video="Next notes"),
            queues={"commute_video": [{"name": "Video: next", "body": "@next_video"},
                                      {"name": "Video: second", "body": "Second notes"}]},
            fallback={"commute_video": {"name": "Video: fallback", "body": "@next_video"}},
        )
        self.videos = {
            n: dict(item(f"v{n}", f"Video: {n}", datetime.date(2026, 12, n), notes=f"Notes {n}"), list="Videos")
            for n in range(5, 12)
        }
        self.videos[6].update(completed=True, completed_at=self.STAMP, list="Study")
        self.fake.rows = list(self.videos.values())
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-12-03"})

    def test_completed_video_moves_and_the_later_contents_slide_one_slot(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            lines = self.close()
        self.assertEqual(self.layout(), [
            ("2026-12-04", "v6", "Video: 6", "Notes 6\n\n[Done ahead · 12/4]", True, "Study"),
            ("2026-12-05", "v5", "Video: 5", "Notes 5", False, "Videos"),
            ("2026-12-06", "new7", "Video: 7", "Notes 7", False, "Study"),
            ("2026-12-07", "v7", "Video: 8", "Notes 8", False, "Videos"),
            ("2026-12-08", "v8", "Video: 9", "Notes 9", False, "Videos"),
            ("2026-12-09", "v9", "Video: 10", "Notes 10", False, "Videos"),
            ("2026-12-10", "v10", "Video: 11", "Notes 11", False, "Videos"),
            ("2026-12-11", "v11", "Video: next", "Next notes", False, "Videos"),
        ])
        self.assertEqual(self.videos[6]["completed_at"], self.STAMP)
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["commute_video"], 1)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show", "update", "add"])
        self.assertIn("done-ahead commute_video 12/6 Video: 6 -> 12/4", output.getvalue().splitlines())
        self.assertIn("done-ahead: commute_video 1 re-dated, 5 pulled forward", lines)

    def test_two_openings_on_opposite_sides_of_the_three_am_cut(self):
        self.videos[6]["completed_at"] = "2026-12-05T02:30:00+09:00"
        self.videos[8].update(completed=True, completed_at="2026-12-05T03:30:00+09:00")
        lines = self.close()
        self.assertEqual((self.videos[6]["date"], self.videos[8]["date"]), ("2026-12-04", "2026-12-05"))
        self.assertEqual(self.fake.added, [("2026-12-06", "Video: 7", "Notes 7"), ("2026-12-08", "Video: 10", "Notes 10")])
        self.assertEqual([self.videos[n]["title"] for n in (5, 7, 9, 10, 11)],
                         ["Video: 5", "Video: 9", "Video: 11", "Video: next", "Video: second"])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["commute_video"], 2)
        self.assertIn("done-ahead: commute_video 2 re-dated, 4 pulled forward", lines)

    def test_only_enabled_study_streams_move_even_when_ck_is_listed(self):
        other = [
            dict(item(title, title, self.TODAY, completed=True), list=list_name, completed_at=self.STAMP)
            for title, list_name in [("Lesson: sample", "Study"), ("Chess King 10 tasks ①", "Chess King"),
                                     ("Rapid game 1", "Games"), ("Threat quiz x10", "Puzzles"), ("Weekly check", "Chess training")]
        ]
        original = [row.copy() for row in other]
        self.fake.rows.extend(other)
        self.close(readout_day="2026-12-04")
        self.assertEqual(other[0], original[0])
        self.assertEqual(other[2:], original[2:])
        self.assertEqual(other[1]["date"], "2026-12-05")
        self.assertNotIn("[Done ahead", other[1]["notes"])
        checked_round = other[1].copy()
        self.plan["done_ahead_streams"] += ["sat_lesson", "ck"]
        self.plan["fallback"]["sat_lesson"] = {"name": "Lesson: next", "body": "Practice"}
        lines = self.close(readout_day="2026-12-04")
        self.assertEqual(other[0], dict(original[0], date="2026-12-04", notes="link\n\n[Done ahead · 12/4]"))
        self.assertEqual(other[1], checked_round)
        self.assertEqual(other[2:], original[2:])
        self.assertEqual(self.fake.added[-1], ("2026-12-05", "Lesson: next", "Practice"))
        self.assertEqual([line for line in lines if line.startswith("done-ahead:")],
                         ["done-ahead: sat_lesson 1 re-dated, 0 pulled forward"])

    def test_shipped_setting_moves_weekday_saturday_and_sunday_study(self):
        shipped = cd.load_json(EXAMPLE_PLAN, None)
        self.plan["done_ahead_streams"] = shipped["done_ahead_streams"]
        self.plan["markers"] = shipped["markers"]
        study = [("weekday_lesson", 7, "Lesson: Monday"), ("sat_lesson", 5, "Lesson: Saturday"),
                 ("sat_course", 5, "Course: Saturday"), ("sat_book", 5, "Tactics book sample"),
                 ("sun_lesson", 6, "(optional) Lesson: Sunday")]
        for stream, day, title in study:
            self.fake.rows.append(dict(item(stream, title, datetime.date(2026, 12, day), completed=True),
                                       list="Study", completed_at=self.STAMP))
            self.plan["fallback"][stream] = {"name": title + " part two", "body": stream + " notes"}
        lines = self.close()
        rows = {row["id"]: row for row in self.fake.rows}
        for stream, day, title in study:
            with self.subTest(stream=stream):
                self.assertEqual((rows[stream]["date"], rows[stream]["notes"], rows[stream]["completed"]),
                                 ("2026-12-04", "link\n\n[Done ahead · 12/4]", True))
                self.assertIn((f"2026-12-{day:02d}", title + " part two", stream + " notes"), self.fake.added)
                self.assertIn(f"done-ahead: {stream} 1 re-dated, 0 pulled forward", lines)

    def test_video_and_lesson_pull_from_their_own_holders_and_queues(self):
        self.plan["done_ahead_streams"].append("weekday_lesson")
        self.plan["queues"]["weekday_lesson"] = [{"name": "Lesson: next", "body": "Next exercise"}]
        for day in (7, 8):
            self.fake.rows.append(dict(item(f"l{day}", f"Lesson: {day}", datetime.date(2026, 12, day),
                                            completed=day == 7, notes=f"Exercise {day}"), list="Study", completed_at=self.STAMP))
        lines = self.close()
        self.assertEqual(self.fake.added, [("2026-12-06", "Video: 7", "Notes 7"), ("2026-12-07", "Lesson: 8", "Exercise 8")])
        rows = {r["id"]: r for r in self.fake.rows}
        self.assertEqual((rows["v6"]["date"], rows["l7"]["date"]), ("2026-12-04", "2026-12-04"))
        self.assertEqual((rows["v11"]["title"], rows["v11"]["notes"]), ("Video: next", "Next notes"))
        self.assertEqual((rows["l8"]["title"], rows["l8"]["notes"]), ("Lesson: next", "Next exercise"))
        self.assertEqual([line for line in lines if line.startswith("done-ahead:")],
                         ["done-ahead: commute_video 1 re-dated, 5 pulled forward",
                          "done-ahead: weekday_lesson 1 re-dated, 1 pulled forward"])
        state = cd.load_json(cd.STATE_PATH, {})
        self.assertEqual((state["commute_video"], state["weekday_lesson"]), (1, 1))

    def test_a_stamp_on_an_already_closed_day_still_moves_the_video(self):
        self.videos[7].update(completed=True, completed_at="2026-12-03T12:00:00+09:00")
        self.close()
        self.assertEqual((self.videos[7]["date"], self.videos[7]["notes"]),
                         ("2026-12-03", "Notes 7\n\n[Done ahead · 12/3]"))

    def test_skips_missing_same_day_and_later_stamps_and_dates_outside_the_horizon(self):
        del self.videos[6]["completed_at"]
        self.videos[7].update(completed=True, completed_at="2026-12-07T12:00:00+09:00")
        self.videos[8].update(completed=True, completed_at="2026-12-09T12:00:00+09:00")
        self.videos[9]["completed_at"] = self.STAMP
        self.fake.rows.extend(dict(self.videos[6], id=date, date=date, completed_at="2026-12-01T12:00:00+09:00")
                              for date in ("2026-12-04", "2026-12-12", ""))
        before = self.layout()
        lines = self.close()
        self.assertEqual(self.layout(), before)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertFalse(any(line.startswith("done-ahead:") for line in lines))

    def test_skips_a_video_edited_between_reads_including_a_changed_completion_stamp(self):
        self.videos[7].update(completed=True, completed_at=self.STAMP)

        def edit(months, user):
            self.videos[6]["notes"] = "Edited"
            self.videos[7]["completed_at"] = "2026-12-03T12:00:00+09:00"
            return []

        with mock.patch.object(cd, "fetch_rapid_games", edit):
            lines = self.close()
        self.assertEqual((self.videos[6]["date"], self.videos[6]["notes"]), ("2026-12-06", "Edited"))
        self.assertEqual(self.videos[7]["date"], "2026-12-07")
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertFalse(any(line.startswith("done-ahead:") for line in lines))

    def test_an_undone_video_and_an_opening_share_the_same_shift(self):
        self.fake.rows.append(dict(self.videos[5], id="past", date="2026-12-04", title="Video: past", notes="Past notes"))
        lines = self.close()
        self.assertEqual(self.layout(), [
            ("2026-12-04", "v6", "Video: 6", "Notes 6\n\n[Done ahead · 12/4]", True, "Study"),
            ("2026-12-05", "v5", "Video: past", "Past notes\n(moved from 12/4)", False, "Videos"),
            ("2026-12-06", "new7", "Video: 5", "Notes 5", False, "Study"),
        ] + [(f"2026-12-{n:02d}", f"v{n}", f"Video: {n}", f"Notes {n}", False, "Videos") for n in range(7, 12)])
        self.assertNotIn("commute_video", cd.load_json(cd.STATE_PATH, {}))
        self.assertIn("done-ahead: commute_video 1 re-dated, 0 pulled forward", lines)

    def test_multipart_queue_remainder_is_one_carry_entry_for_the_new_day(self):
        parts = [{"name": f"Video: part {n}", "body": "@next_video"} for n in (1, 2, 3)]
        self.plan["queues"]["commute_video"][0] = {"items": parts}
        self.plan["horizon_days"] = 7

        def build(plan, state, day, config):
            self.assertEqual(day.isoformat(), "2026-12-12")
            self.assertEqual(state["carry"]["commute_video"], [{"items": parts[1:]}])
            return add_days.build_day(plan, state, day, config)

        with mock.patch.object(cd, "build_day", build):
            self.close()
        self.assertEqual((self.videos[11]["title"], self.videos[11]["notes"]), ("Video: part 1", "Next notes"))
        self.assertEqual([(r["title"], r["notes"]) for r in self.fake.rows if r["date"] == "2026-12-12" and r["list"] == "Videos"],
                         [("Video: part 2", "Next notes"), ("Video: part 3", "Next notes")])
        state = cd.load_json(cd.STATE_PATH, {})
        self.assertEqual((state["commute_video"], state["carry"]["commute_video"]), (1, []))

    def test_fillers_use_carry_first_and_fallback_when_the_queue_is_spent(self):
        self.videos[11].update(completed=True, completed_at=self.STAMP)
        cd.save_json(cd.STATE_PATH, {"commute_video": 2, "carry": {"commute_video": [{"name": "Video: carried", "body": "@next_video"}]}})
        self.close()
        self.assertEqual((self.videos[10]["title"], self.videos[10]["notes"]), ("Video: carried", "Next notes"))
        self.assertEqual(self.fake.added[-1], ("2026-12-11", "Video: fallback", "Next notes"))
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["commute_video"], 2)

    def test_dry_run_previews_the_update_and_addition_without_writing(self):
        before = self.layout()
        state = Path(cd.STATE_PATH).read_bytes()
        with mock.patch.object(cd, "save_json", wraps=cd.save_json) as save, contextlib.redirect_stdout(io.StringIO()) as output:
            self.close(dry_run=True)
        lines = output.getvalue().splitlines()
        changes = [json.loads(line[7:]) for line in lines if line.startswith("update ")]
        self.assertIn({"id": "v6", "newDate": "2026-12-04", "body": "Notes 6\n\n[Done ahead · 12/4]"}, changes)
        self.assertEqual([line for line in lines if line.startswith("add ")], ["add 2026-12-06 | Video: 7 | Notes 7 | Study"])
        self.assertIn("done-ahead: commute_video 1 re-dated, 5 pulled forward", lines)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertEqual(self.layout(), before)
        self.assertEqual(Path(cd.STATE_PATH).read_bytes(), state)
        save.assert_not_called()

    def test_failed_add_preserves_each_streams_pending_contents_in_order(self):
        self.videos[8].update(completed=True, completed_at=self.STAMP)
        self.fake.rows.extend(dict(item(f"k{n}", title, datetime.date(2026, 12, n), notes="Round notes"), list="Chess King")
                              for n, title in [(6, "Chess King: Mixed defense 2 tasks"), (7, "Chess King: next round")])
        video_tail = {"name": "Video: keep", "body": "Later"}
        king_tail = {"name": "Chess King: keep", "body": "Later"}
        cd.save_json(cd.STATE_PATH, {"carry": {"commute_video": self.plan["queues"]["commute_video"] + [video_tail],
                                                "ck": [king_tail, king_tail]}})
        with mock.patch.object(cd, "add_items", side_effect=RuntimeError("test add failure")):
            with self.assertRaisesRegex(RuntimeError, "test add failure"):
                self.close(solves=[solve(970306, 1), solve(970307, 1)])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["carry"], {
            "commute_video": [{"name": "Video: 7", "body": "Notes 7"}, {"name": "Video: 10", "body": "Notes 10"}, video_tail],
            "ck": [{"name": "Chess King: next round", "body": "Round notes"}, king_tail],
        })

    def test_video_and_chess_king_reports_count_their_own_pulls(self):
        self.fake.rows.extend(dict(item(f"k{n}", title, datetime.date(2026, 12, n)), list="Chess King")
                              for n, title in [(6, "Chess King: Mixed defense 2 tasks"), (7, "Chess King: next round")])
        lines = self.close(solves=[solve(970306, 1), solve(970307, 1)])
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 1 round(s) forward", lines)
        self.assertIn("done-ahead: commute_video 1 re-dated, 5 pulled forward", lines)
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["carry"], {"ck": [], "commute_video": []})

    def test_repeated_close_and_the_next_night_leave_the_moved_video_alone(self):
        self.videos[6]["completed_at"] = "2026-12-05T03:30:00+09:00"
        self.close()
        moved = self.videos[6].copy()
        self.assertEqual(moved["date"], "2026-12-05")
        for day in (self.TODAY, self.TODAY + datetime.timedelta(days=1)):
            lines = self.close(today=day)
            self.assertIn(moved, self.fake.rows)
            self.assertFalse(any(line.startswith("done-ahead:") for line in lines))


class SundayLessonTest(DoneAheadCloseTestCase):
    def setUp(self):
        super().setUp()
        shipped = cd.load_json(EXAMPLE_PLAN, None)
        daily = [{"name": "Practice game", "body": "Play", "category": "games"}]
        self.plan = dict(
            PLAN, horizon_days=8, markers=shipped["markers"], done_ahead_streams=shipped["done_ahead_streams"],
            templates={"weekday": daily, "saturday": daily, "sunday": [{"queue": "sun_lesson", "category": "study"}]},
            queues={"sun_lesson": [{"name": "(optional) Lesson: A", "body": "Next exercise"}],
                    "weekday_lesson": [{"name": "Lesson: E", "body": "E notes"}]},
        )
        self.a = dict(item("a", "(optional) Lesson: A", datetime.date(2026, 12, 6), completed=True, notes="A notes"),
                      list=LISTS["general"], completed_at=self.STAMP)
        self.b = dict(item("b", "(optional) Lesson: B", datetime.date(2026, 12, 13), notes="B notes"), list="Study")
        self.fake.rows = [self.a]
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-12-03"})

    def test_one_sunday_uses_one_queue_entry_and_logs_the_completed_lesson_on_friday(self):
        self.plan["horizon_days"] = 1
        lines = self.close()
        self.assertEqual(self.layout(), [
            ("2026-12-04", "a", "(optional) Lesson: A", "A notes\n\n[Done ahead · 12/4]", True, LISTS["general"]),
            ("2026-12-06", "new1", "(optional) Lesson: A", "Next exercise", False, LISTS["general"]),
        ])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["sun_lesson"], 1)
        self.assertIn("done-ahead: sun_lesson 1 re-dated, 0 pulled forward", lines)
        self.assertEqual(cd.load_json(cd.STUDY_LOG_PATH, []), [{
            "item_id": "a", "day": "2026-12-04", "kind": "sun_lesson", "title": "(optional) Lesson: A",
            "url": None, "principles": [],
        }])

    def test_two_sundays_pull_the_second_lesson_forward_then_fill_its_slot_from_the_queue(self):
        self.fake.rows.append(self.b)
        lines = self.close()
        lessons = [row for row in self.layout() if row[-1] != "Games"]
        self.assertEqual(lessons, [
            ("2026-12-04", "a", "(optional) Lesson: A", "A notes\n\n[Done ahead · 12/4]", True, LISTS["general"]),
            ("2026-12-06", "new2", "(optional) Lesson: B", "B notes", False, LISTS["general"]),
            ("2026-12-13", "b", "(optional) Lesson: A", "Next exercise", False, "Study"),
        ])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["sun_lesson"], 1)
        self.assertIn("done-ahead: sun_lesson 1 re-dated, 1 pulled forward", lines)

    def test_undone_sunday_replaces_the_next_lesson_and_carries_the_displaced_lesson_to_a_later_sunday(self):
        self.a["completed"] = False
        del self.a["completed_at"]
        self.fake.rows.append(self.b)
        self.plan["horizon_days"] = 6
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-12-05"})
        lines = self.close(today=datetime.date(2026, 12, 7))
        self.assertEqual([row for row in self.layout() if row[-1] != "Games"], [
            ("2026-12-13", "b", "(optional) Lesson: A", "A notes\n(moved from 12/6)", False, "Study"),
        ])
        self.assertFalse(any(line.startswith("left open:") for line in lines))
        state = cd.load_json(cd.STATE_PATH, {})
        self.assertEqual(state["carry"]["sun_lesson"], [{"name": "(optional) Lesson: B", "body": "B notes"}])
        rows = add_days.build_day(self.plan, state, datetime.date(2026, 12, 20), cd.settings(self.plan))
        self.assertEqual(rows, [("2026-12-20", "(optional) Lesson: B", "B notes", "Study", 0)])
        self.assertEqual(state["carry"]["sun_lesson"], [])
        self.assertEqual(state.get("sun_lesson", 0), 0)

    def test_weekday_and_sunday_lessons_slide_independently_in_the_same_close(self):
        self.fake.rows.extend([
            self.b,
            dict(item("c", "Lesson: C", datetime.date(2026, 12, 7), completed=True, notes="C notes"),
                 list="Study", completed_at=self.STAMP),
            dict(item("d", "Lesson: D", datetime.date(2026, 12, 8), notes="D notes"), list="Study"),
        ])
        lines = self.close()
        self.assertEqual([row for row in self.layout() if row[-1] != "Games"], [
            ("2026-12-04", "a", "(optional) Lesson: A", "A notes\n\n[Done ahead · 12/4]", True, LISTS["general"]),
            ("2026-12-04", "c", "Lesson: C", "C notes\n\n[Done ahead · 12/4]", True, "Study"),
            ("2026-12-06", "new4", "(optional) Lesson: B", "B notes", False, LISTS["general"]),
            ("2026-12-07", "new5", "Lesson: D", "D notes", False, "Study"),
            ("2026-12-08", "d", "Lesson: E", "E notes", False, "Study"),
            ("2026-12-13", "b", "(optional) Lesson: A", "Next exercise", False, "Study"),
        ])
        self.assertIn("done-ahead: sun_lesson 1 re-dated, 1 pulled forward", lines)
        self.assertIn("done-ahead: weekday_lesson 1 re-dated, 1 pulled forward", lines)
        state = cd.load_json(cd.STATE_PATH, {})
        self.assertEqual((state["sun_lesson"], state["weekday_lesson"]), (1, 1))


class TickedRoundTest(DoneAheadCloseTestCase):
    COUNT = "Chess King: Mixed defense 2 tasks"
    SETTLED = "Owner notes\n\n[Result · 12/4 solved ahead] (ticked by hand)\nnothing found in the records"

    def setUp(self):
        super().setUp()
        self.plan = dict(PLAN, horizon_days=3)
        self.round = dict(item("early", self.COUNT, datetime.date(2026, 12, 6), completed=True, notes="Owner notes"),
                          list="Chess King")
        self.fake.rows = [self.round] + [
            dict(item(f"k{n}", f"Chess King: Round {n}", datetime.date(2026, 12, n), notes=f"Notes {n}"), list="Chess King")
            for n in (7, 8)
        ]
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-12-03"})

    def assert_pulled_layout(self, date, notes):
        self.assertEqual(self.layout(), [
            (date, "early", self.COUNT, notes, True, "Chess King"),
            ("2026-12-06", "new3", "Chess King: Round 7", "Notes 7", False, "Chess King"),
            ("2026-12-07", "k7", "Chess King: Round 8", "Notes 8", False, "Chess King"),
            ("2026-12-08", "k8", "Chess King 10 tasks ①", "c", False, "Chess King"),
        ])

    def test_a_ticked_count_round_with_a_solve_moves_to_the_closing_day_and_pulls_later_rounds(self):
        self.round["completed_at"] = "2026-12-03T22:00:00+09:00"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            lines = self.close(solves=[solve(970306, 1)])
        self.assert_pulled_layout("2026-12-04", "Owner notes\n\n[Result · 12/4 solved ahead] (ticked by hand)\n"
                                                "clean 1/1 · average score 1.00 (max 1.0)")
        self.assertIn(f"ck-ahead 12/6 {self.COUNT} -> ticked (1/2), moved to 12/4", output.getvalue().splitlines())
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 2 round(s) forward", lines)

    def test_a_round_solved_ahead_pulls_across_three_slot_days_and_fills_the_tail(self):
        template = SLOTS + [dict(SLOTS[-1], name="Chess King 10 tasks ③")]
        self.plan.update(horizon_days=2, templates=dict.fromkeys(PLAN["templates"], template))
        self.round["completed"] = False
        self.fake.rows = [self.round]
        sunday, monday = "2026-12-06", "2026-12-07"
        open_slots = [(sunday, 5, "B"), (sunday, 6, "A"), (monday, 5, "E"), (monday, 6, "D"), (monday, 7, "C")]
        add_days.add_items(self.plan, [(day, f"Chess King: Round {letter}", "Round notes", "Chess King", slot)
                                       for day, slot, letter in open_slots])

        lines = self.close(solves=[solve(970306, 1), solve(970307, 1)])
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 3 round(s) forward", lines)
        self.assertEqual((self.round["date"], self.round["completed"]), ("2026-12-04", True))
        open_rounds = sorted((row for row in cd.load_items(["Chess King"]) if not row["completed"]), key=cd.stream_order)
        self.assertEqual([(row["date"], row["title"]) for row in open_rounds], [
            (sunday, "Chess King: Round B"), (sunday, "Chess King: Round A"), (sunday, "Chess King: Round E"),
            (monday, "Chess King: Round D"), (monday, "Chess King: Round C"), (monday, "Chess King 10 tasks ③"),
        ])
        self.assertEqual(open_rounds[-1]["notes"], self.plan["texts"]["ck"])

    def test_a_ticked_round_without_solves_moves_to_its_earlier_completion_day(self):
        self.round["completed_at"] = "2026-12-03T22:00:00+09:00"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            lines = self.close()
        self.assert_pulled_layout("2026-12-03", self.SETTLED)
        self.assertIn(f"ck-ahead 12/6 {self.COUNT} -> ticked (0/2), moved to 12/3", output.getvalue().splitlines())
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 2 round(s) forward", lines)

    def test_a_ticked_round_without_solves_or_a_stamp_stays_and_opens_no_slot(self):
        before = [row.copy() for row in self.fake.rows]
        lines = self.close()
        self.assertEqual(self.fake.rows, [dict(before[0], notes=self.SETTLED)] + before[1:])
        self.assertFalse(any(line.startswith("ck-ahead:") for line in lines))

    def test_a_ticked_range_uses_the_solved_positions_in_its_result(self):
        self.round.update(title="Chess King: Defense Level 3 #1~2", completed_at="2026-12-03T22:00:00+09:00")
        block = {"course": 98, "lesson": 57, "tasks": [[1, 970301, True, 1, None], [2, 970302, False, 0, None]]}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            lines = self.close(ranges=[block])
        self.assertEqual((self.round["date"], self.round["notes"]),
                         ("2026-12-04", "Owner notes\n\n[Result · 12/4 solved ahead] (ticked by hand)\n"
                                        "clean 1/1 · average score 1.00 (max 1.0)"))
        self.assertIn("ck-ahead 12/6 Chess King: Defense Level 3 #1~2 -> ticked, moved to 12/4", output.getvalue().splitlines())
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 2 round(s) forward", lines)

    def test_an_edit_cancels_only_that_ticked_rounds_move_and_opening(self):
        settled = dict(self.round, id="settled", notes=self.SETTLED, completed_at=self.STAMP)
        self.fake.rows.append(settled)

        def edit(months, user):
            self.round["notes"] = "Edited during the close"
            return []

        with mock.patch.object(cd, "fetch_rapid_games", edit):
            lines = self.close(solves=[solve(970306, 1)])
        self.assertEqual((self.round["date"], self.round["notes"]), ("2026-12-06", "Edited during the close"))
        self.assertEqual((settled["date"], settled["notes"]), ("2026-12-04", self.SETTLED))
        self.assertEqual(self.fake.added, [("2026-12-06", "Chess King: Round 7", "Notes 7")])
        self.assertIn("skipped: 1 item(s) changed during the close", lines)
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 2 round(s) forward", lines)

    def test_catch_up_preserves_the_existing_block_and_pulls_the_exact_rounds_once(self):
        notes = self.SETTLED + "\n\nOwner follow-up"
        self.round.update(notes=notes, completed_at=self.STAMP)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            lines = self.close()
        self.assert_pulled_layout("2026-12-04", notes)
        self.assertEqual([line for line in output.getvalue().splitlines() if line.startswith("ck-ahead ")],
                         [f"ck-ahead 12/6 {self.COUNT} -> ticked, moved to 12/4"])
        self.assertIn("ck-ahead: 1 done early, 0 partial, pulled 2 round(s) forward", lines)
        before = self.round.copy()
        self.fake.commands.clear()
        lines = self.close(today=datetime.date(2026, 12, 6))
        self.assertIn(before, self.fake.rows)
        self.assertNotIn("update", [command for command, _ in self.fake.commands])
        self.assertFalse(any(line.startswith("ck-ahead:") for line in lines))

    def test_a_stale_readout_skips_both_an_already_settled_and_a_newly_ticked_round(self):
        self.round.update(notes=self.SETTLED, completed_at=self.STAMP)
        self.fake.rows[1].update(title=self.COUNT, completed=True, completed_at=self.STAMP)
        before = self.layout()
        lines = self.close(readout_day="2026-12-04", solves=[solve(970306, 1)])
        self.assertEqual(self.layout(), before)
        self.assertEqual([cmd for cmd, _ in self.fake.commands], ["show", "show"])
        self.assertFalse(any(line.startswith("ck-ahead:") for line in lines))

    def test_catch_up_requires_a_scheduled_day_in_the_horizon_and_an_earlier_stamp(self):
        self.round.update(notes=self.SETTLED, completed_at="2026-12-06T22:00:00+09:00")
        self.fake.rows.extend(dict(self.round, id=date, date=date, completed_at="2026-12-01T22:00:00+09:00")
                              for date in ("2026-12-04", "2026-12-09"))
        self.fake.rows.append(dict(self.round, id="no-stamp", completed_at=""))
        before = self.layout()
        lines = self.close()
        self.assertEqual(self.layout(), before)
        self.assertFalse(any(line.startswith("ck-ahead:") for line in lines))


class UndoneCloseTest(FakeCloseTestCase):
    def setUp(self):
        super().setUp()
        template = SLOTS + [
            {"name": "Review the game", "aliases": ["Old recap"], "body": "@retry", "category": "games"},
            {"name": "Optional rapid game", "body": "@game3", "category": "games"},
        ]
        weekly = {"name": "Weekly review", "aliases": ["Weekly check"], "body": "@weekly_check"}
        self.plan = dict(PLAN, templates=dict(PLAN["templates"], weekday=template, sunday=SLOTS + [weekly]),
                         texts=dict(PLAN["texts"], retry="Review it", game3="Play it", weekly_check="Weekly notes"), horizon_days=2,
                         protected_lists=["Private"])
        cd.save_json(cd.PLAN_PATH, self.plan)
        self.folder = Path(cd.DELETED_DIR)
        self.backup = self.folder / "2026-12-01.tsv"
        self.moved_backup = self.folder / "2026-12-01.moved.tsv"
        self.board.put("threats", [], {})

    def add_daily_rows(self):
        rows = [
            dict(item("game", "Rapid game one (old name)", notes="First line\n\nLast line"), list="Games"),
            dict(item("quiz", "Threat quiz (old name)", notes="Try ×10"), list="Puzzles"),
            dict(item("review", "Old recap", notes=""), list="Games"),
            dict(item("optional", "Optional rapid game", notes="If time permits"), list="Games"),
        ]
        self.fake.rows.extend(rows)
        return ("2026-12-01\tRapid game one (old name)\tFirst line\\n\\nLast line\tGames\tgame\n"
                "2026-12-01\tThreat quiz (old name)\tTry ×10\tPuzzles\tquiz\n"
                "2026-12-01\tOld recap\t\tGames\treview\n"
                "2026-12-01\tOptional rapid game\tIf time permits\tGames\toptional\n")

    def test_nine_mate_solves_leave_the_item_untouched_until_deleted(self):
        row = self.mate_item()
        self.apply(mate_result([solve(i, 1, course=42, lesson=85) for i in range(9)]))
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> untouched (9/10 solved)", self.logged)
        self.assertNotIn(row, self.fake.rows)

    def test_other_attempts_of_the_day_do_not_count_for_the_mate_slot(self):
        self.mate_item()
        attempt = {"day": str(DAY), "course": 98, "lesson": 57, "theme": "Mixed", "progress": 1}
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"42/85": []}, "attempts": [dict(attempt, task_id=n) for n in range(9)]})
        self.apply(mate_result([solve(70, 1, course=42, lesson=85)]))
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> untouched (1/10 solved)", self.logged)

    def test_earlier_open_mate_item_is_not_settled_for_the_closing_day(self):
        earlier = self.mate_item(day=DAY - datetime.timedelta(days=1))
        with mock.patch.object(cd, "check_ck_readout", wraps=cd.check_ck_readout) as readout:
            health = self.apply(mate_result([solve(i, 1, course=42, lesson=85) for i in range(10)]))
        self.assertEqual(readout.call_args.kwargs["failed_modes"], set())
        self.assertEqual(health["problems"], [])
        self.assertFalse(earlier["completed"])
        self.assertIn("ck-mate: 10 solve(s) on 12/1, no item", self.logged)

    def rebuild_mate_snapshot(self):
        row = self.mate_item(seeded=False, partial_min_share=0.1)
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"98/57": [970301]}, "attempts": []})
        full = self.path("full.json")
        cd.save_json(full, {"ok": True, "full": True, "at": "2026-12-01T04:00:00+09:00",
                            "lessons": {"98/57": {"970301": 1}, "42/85": {"1": 1}}})
        cd.save_snapshot(argparse.Namespace(json=full))
        return row

    def test_full_snapshot_credits_new_mate_solve_before_seen_catches_up(self):
        row = self.rebuild_mate_snapshot()
        self.apply(mate_result([solve(2, 1, course=42, lesson=85)]))
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> partial (1/10 solved)", self.logged)
        self.assertTrue(row["completed"])
        attempt, = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual((attempt["task_id"], attempt["item_id"]), (2, row["id"]))
        self.assertNotIn("not seeded", "\n".join(self.logged))

    def test_full_snapshot_old_readout_leaves_mate_open_without_credit(self):
        row = self.rebuild_mate_snapshot()
        before = dict(row)
        self.apply(ck_result([solve(2, 1, course=42, lesson=85)]))
        self.assertIn("ck-mate: not read (no mate lessons in the readout)", self.logged)
        self.assertIn(row, self.fake.rows)
        self.assertEqual(row, before)
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual(tracker["attempts"], [])
        self.assertEqual(tracker["seen"]["42/85"], [1])

    def test_old_readout_preserves_hand_tick_and_leaves_mate_unseeded(self):
        row = self.mate_item(seeded=False, completed=True)
        before = dict(row)
        result = ck_result([solve(i, 1, course=42, lesson=85) for i in range(10)])
        health = self.apply(result)
        self.assertEqual(row, before)
        line = "ck-mate: not read (no mate lessons in the readout)"
        self.assertIn(line, self.logged)
        self.assertIn(("Chess King mate lessons", line), [(p["step"], p["line"]) for p in health["problems"]])
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual(tracker["attempts"], [])
        self.assertTrue(tracker["seen"].keys().isdisjoint(mate_result([])["mate"]))
        self.assertTrue(cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"].keys().isdisjoint(mate_result([])["mate"]))

    def test_mate_error_leaves_the_item_open(self):
        row = self.mate_item()
        before = dict(row)
        self.apply(dict(mate_result([]), mateError="task list timeout"))
        self.assertIn(row, self.fake.rows)
        self.assertEqual(row, before)
        self.assertIn("ck-mate: not read (task list timeout)", self.logged)

    def test_incomplete_mate_map_leaves_the_item_open(self):
        row = self.mate_item()
        result = mate_result([])
        del result["mate"]["9/6"]
        del result["mate"]["42/85"]
        self.apply(result)
        self.assertIn(row, self.fake.rows)
        self.assertIn("ck-mate: not read (missing 42/85, 9/6)", self.logged)

    def test_unseeded_mate_read_absorbs_history_and_next_read_credits_one(self):
        row = self.mate_item(seeded=False)
        before = dict(row)
        solves = [solve(i, 0.5, course=42, lesson=85, task={"fen": MADE_UP_FEN, "line": ["Rd8#"]}) for i in range(24)]
        result = mate_result(solves)
        health = self.apply(result)
        line = "ck-mate: not seeded, absorbed 24"
        self.assertIn(line, self.logged)
        self.assertIn(("Chess King mate seed", line), [(p["step"], p["line"]) for p in health["problems"]])
        self.assertIn(row, self.fake.rows)
        self.assertEqual(row, before)
        tracker = cd.load_json(cd.CK_ATTEMPTS_PATH, None)
        self.assertEqual((tracker["attempts"], cd.load_json(cd.CK_MISSES_PATH, None)), ([], []))
        lessons = cd.load_json(cd.CK_SNAPSHOT_PATH, None)["lessons"]
        for key in result["mate"]:
            ids = list(range(24)) if key == "42/85" else []
            self.assertEqual(lessons[key], {str(i): 0.5 for i in ids})
            self.assertEqual(tracker["seen"][key], ids)
        next_item = dict(row, id="next-mate", date=str(TODAY))
        self.fake.rows.append(next_item)
        self.apply(dict(mate_result([solve(24, 1, course=42, lesson=85)]), at="2026-12-03T03:10:00+09:00"), today="2026-12-03")
        attempt, = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual((attempt["task_id"], attempt["item_id"], attempt["day"]), (24, "next-mate", str(TODAY)))

    def test_twelve_mate_solves_complete_the_item_and_write_the_miss(self):
        row = self.mate_item(slot_name="Mate defense ×10", aliases=["Simple Defense mate ×10"])
        solves = [solve(i, 1, course=42, lesson=85 if i <= 10 else 86) for i in range(1, 13)]
        solves[0].update(progress=0.5, task={"fen": MADE_UP_FEN, "line": ["Rd8#"]})
        self.apply(mate_result(solves, {"42/85": "Practice › Level 6", "42/86": "Practice › Level 7"}))
        self.assertTrue(row["completed"])
        self.assertEqual(row["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n"
                         "12 solved · Practice › Level 6 ×10 · Practice › Level 7 ×2\n"
                         "clean 11/12 · average score 0.96 (max 1.0)\nmissed id 1 (0.50)")
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> done (12/10 solved)", self.logged)
        attempts = cd.load_json(cd.CK_ATTEMPTS_PATH, None)["attempts"]
        self.assertEqual([(a["task_id"], a["item_id"]) for a in attempts], [(i, "mate") for i in range(1, 13)])
        miss, = cd.load_json(cd.CK_MISSES_PATH, None)
        self.assertEqual((miss["id"], miss["progress"]), ("ck-42-1", 0.5))
        self.assertEqual(json.loads(self.deck.read_text()), {"id": "ck-42-1", "moves": ["Rd8#"],
                         "label": "Chess King · Practice › Level 6", "solve_fen": MADE_UP_FEN})

    def test_partial_mate_day_is_backed_up_with_progress(self):
        row = self.mate_item()
        self.apply(mate_result([solve(i, 1, course=9, lesson=3) for i in range(4)], {"9/3": "Sample"}))
        self.assertNotIn(row, self.fake.rows)
        self.assertIn(f"deleted: 1 undone daily item(s) (1 partial), backup {self.backup}", self.logged)
        self.assertEqual(self.backup.read_text(), "2026-12-01\tSimple Defense mate ×10\tlink\\n\\n[Progress · 12/1]\\n"
                         "4 solved · Sample ×4\\nclean 4/4 · average score 1.00 (max 1.0)\tPuzzles\tmate\n")

    def test_empty_mate_day_deletes_the_daily_item(self):
        row = self.mate_item(slot_name="Mate defense ×10", aliases=["Simple Defense mate ×10"])
        self.apply(mate_result([]))
        self.assertNotIn(row, self.fake.rows)
        self.assertEqual(self.backup.read_text(), "2026-12-01\tSimple Defense mate ×10\tlink\tPuzzles\tmate\n")

    def test_three_mate_solves_keep_a_hand_tick(self):
        row = self.mate_item(slot_name="Mate defense ×10", aliases=["Simple Defense mate ×10"], completed=True)
        self.apply(mate_result([solve(i, 0.5, course=42, lesson=89) for i in range(3)], {"42/89": "Sample"}))
        self.assertEqual(row["notes"].splitlines()[2:], ["[Result · 12/1 auto-checked] (ticked by hand)",
                         "3 solved · Sample ×3", "clean 0/3 · average score 0.50 (max 1.0)",
                         *[f"missed id {i} (0.50)" for i in range(3)]])

    def test_no_mate_solves_keep_a_hand_tick(self):
        row = self.mate_item(completed=True)
        self.apply(mate_result([]))
        self.assertEqual(row["notes"], "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n"
                         "nothing found in the records")

    def test_stale_readout_leaves_the_mate_item_open(self):
        row = self.mate_item(slot_name="Mate defense ×10", aliases=["Simple Defense mate ×10"])
        self.apply(dict(mate_result([]), at="2026-12-01T12:00:00+09:00"))
        self.assertIn(row, self.fake.rows)
        self.assertEqual((row["completed"], row["notes"]), (False, "link"))
        self.assertIn("left open: 1 (readout failed)", self.logged)
        self.assertIn("deleted: none", self.logged)
        self.assertFalse(self.backup.exists())

    def test_mate_slot_counts_only_distinct_tasks_from_the_closing_day(self):
        self.mate_item()
        attempt = {"course": 42, "lesson": 85, "theme": "Sample", "task_id": 71, "progress": 1}
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"42/85": []}, "attempts": [
            dict(attempt, day="2026-11-30", task_id=70), dict(attempt, day=str(DAY))]})
        self.apply(mate_result([solve(i, 1, course=42, lesson=85) for i in (71, 72)], {"42/85": "Sample"}))
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> untouched (2/10 solved)", self.logged)

    def test_repeated_mate_solve_from_yesterday_gets_no_credit_today(self):
        self.mate_item()
        cd.save_json(cd.CK_SNAPSHOT_PATH, {"at": "x", "lessons": {"42/85": {"5": 1}}})
        attempt = {"day": "2026-11-30", "course": 42, "lesson": 85, "task_id": 5, "progress": 1}
        cd.save_json(cd.CK_ATTEMPTS_PATH, {"seen": {"42/85": [5]}, "attempts": [attempt]})
        self.apply(mate_result([solve(i, 1, course=42, lesson=85) for i in (5, 6)]))
        self.assertIn("ck-mate: 12/1 Simple Defense mate ×10 -> untouched (1/10 solved)", self.logged)

    def test_daily_rows_are_backed_up_before_the_single_delete_batch(self):
        rows = self.add_daily_rows()
        previous = "2026-12-01\tPrevious game\tOriginal notes\tGames"
        self.folder.mkdir()
        self.backup.write_text(previous, encoding="utf-8")
        unknown = item("unknown", "Review a different game")
        self.fake.rows.append(unknown)
        outside = [dict(item(name, "Optional rapid game"), list=name) for name in ("Private", "Unrelated")]
        self.fake.rows.extend(outside)
        remaining = [dict(row) for row in self.fake.rows if row["id"] not in ("game", "quiz", "review", "optional")]
        updates = []

        def observe(command, *names, stdin=None):
            if command == "update":
                self.assertEqual(self.backup.read_bytes(), (previous + "\n" + rows).encode("utf-8"))
                updates.append(json.loads(stdin))
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", observe):
            self.apply(ck_result([]))
        self.assertEqual(updates, [[{"id": key, "delete": True} for key in ("game", "quiz", "review", "optional")]])
        self.assertEqual(self.fake.rows, remaining)
        self.assertIn(f"deleted: 4 undone daily item(s), backup {self.backup}", self.logged)
        self.assertIn("left open: 1 unknown item(s)", self.logged)
        self.apply(ck_result([]))
        self.assertIn("deleted: none", self.logged)
        self.assertEqual(self.backup.read_bytes(), (previous + "\n" + rows).encode("utf-8"))

    def test_dry_close_prints_the_rows_and_deletes_without_writing(self):
        rows = self.add_daily_rows()
        self.fake.rows.append(dict(item("past", "Video: first", notes="First notes"), list="Videos"))
        before = [dict(row) for row in self.fake.rows]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.apply(ck_result([]), dry_run=True)
        self.assertIn(f"would append to {self.backup}\n{rows}", out.getvalue())
        self.assertIn(f"would append to {self.moved_backup}\n2026-12-01\tVideo: first\tFirst notes\tVideos\tpast\n", out.getvalue())
        lines = out.getvalue().splitlines()
        self.assertEqual(lines.count("shift commute_video delete 12/1 Video: first"), 1)
        self.assertEqual([line for line in lines if line.startswith("would append to ")],
                         [f"would append to {self.backup}", f"would append to {self.moved_backup}"])
        changes = [json.loads(line[7:]) for line in lines if line.startswith("update ")]
        self.assertEqual(changes, [{"id": key, "delete": True} for key in ("past", "game", "quiz", "review", "optional")])
        self.assertIn(f"deleted: 4 undone daily item(s), backup {self.backup}", out.getvalue().splitlines())
        self.assertIn(f"shift: backup {self.moved_backup} for 1 moved item(s)", out.getvalue().splitlines())
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.fake.rows, before)
        self.assertEqual({cmd for cmd, _ in self.fake.commands}, {"show"})

    def test_first_close_groups_backups_by_day_and_preserves_items_outside_the_range(self):
        cd.save_json(cd.STATE_PATH, {})
        sunday = datetime.date(2026, 11, 29)
        monday = datetime.date(2026, 11, 30)
        outside = [item("earlier", "Threat quiz x10", day=sunday), item("today", "Old recap", day=TODAY)]
        self.fake.rows.extend(outside + [item("first", "Rapid game 1", day=monday), item("second", "Old recap")])
        self.apply(ck_result([]))
        earlier_backup = self.folder / "2026-11-30.tsv"
        self.assertEqual(earlier_backup.read_text(encoding="utf-8"), "2026-11-30\tRapid game 1\tlink\tChess training\tfirst\n")
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tOld recap\tlink\tChess training\tsecond\n")
        self.assertEqual(set(self.folder.iterdir()), {earlier_backup, self.backup})
        self.assertEqual([line for line in self.logged if line.startswith("deleted:")],
                         [f"deleted: 2 undone daily item(s), backup {earlier_backup}, {self.backup}"])
        self.assertEqual({r["id"] for r in self.fake.rows}, {"g1", "g2", "g3", "g4", "earlier", "today"})
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], DAY.isoformat())

    def test_partial_puzzle_is_checked_and_paused_puzzle_is_backed_up_and_deleted(self):
        self.board.put("safety", [{"id": "s1"}], {"s1": {"history": [
            safety_attempt("2026-12-01T09:00:00Z", "safe", "safe")
        ]}}, {DAY.isoformat(): 4})
        partial = dict(item("partial", "Safety check x10"), list="Puzzles")
        paused = dict(item("paused", "Threat quiz x10", notes="Link\n[On hold · 12/1]"), list="Puzzles")
        self.fake.rows.extend([partial, paused])
        self.apply(ck_result([]))
        self.assertIn(partial, self.fake.rows)
        self.assertTrue(partial["completed"])
        self.assertEqual(partial["notes"], "link\n\n[Result · 12/1 partial · auto-checked]\n"
                         "1 answered of 4 served · right first try 1/1 (unsafe 0/0, flagged 0/0 · safe 1/1) · "
                         "false alarms 0 · median 10 s/card")
        self.assertNotIn(paused, self.fake.rows)
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "2026-12-01\tThreat quiz x10\tLink\\n[On hold · 12/1]\tPuzzles\tpaused\n")

    def test_empty_queues_only_record_a_result_for_a_hand_tick(self):
        titles = {"threats": "Threat quiz x10", "safety": "Safety check x10",
                  "scan": "Forcing scan ×10", "deck": "Mistake review"}
        for mode, title in titles.items():
            size = {"due": 0, "new": 0} if mode == "deck" else 0
            self.board.put(mode, [], {}, {DAY.isoformat(): size})
            self.fake.rows.append(dict(item(mode, title, completed=(mode == "deck")), list="Puzzles"))
        self.apply(ck_result([]))
        remaining = [row for row in self.fake.rows if row["list"] == "Puzzles"]
        self.assertEqual([(r["id"], r["completed"], r["notes"]) for r in remaining],
                         [("deck", True, "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\nno cards due")])
        self.assertEqual(self.backup.read_text(encoding="utf-8").splitlines(),
                         [f"2026-12-01\t{title}\tlink\tPuzzles\t{mode}" for mode, title in titles.items() if mode != "deck"])

    def test_weekly_check_moves_each_night_until_ticked(self):
        weekly = item("weekly", "Weekly check", day=datetime.date(2026, 11, 29), notes="")
        done_on_target = item("done", "Weekly check", day=DAY, completed=True)
        self.fake.rows.extend([weekly, done_on_target])
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-28"})
        self.apply(ck_result([]))
        self.assertEqual((weekly["date"], weekly["notes"], weekly["completed"]),
                         ("2026-12-02", "(moved from 11/29)\n(moved from 11/30)\n(moved from 12/1)", False))
        self.assertEqual(done_on_target, item("done", "Weekly check", day=DAY, completed=True))
        self.assertFalse(self.folder.exists())
        self.apply(dict(ck_result([]), at="2026-12-02T18:12:00.000Z"), today="2026-12-03")
        self.assertEqual((weekly["date"], weekly["notes"], weekly["completed"]),
                         ("2026-12-03", "(moved from 11/29)\n(moved from 11/30)\n(moved from 12/1)\n(moved from 12/2)", False))
        weekly["completed"] = True
        before = dict(weekly)
        self.apply(dict(ck_result([]), at="2026-12-03T18:12:00.000Z"), today="2026-12-04")
        self.assertEqual(weekly, before)

    def test_carried_weekly_alias_keeps_owner_notes_and_backs_up_the_new_template(self):
        older = item("old", "Weekly check", day=datetime.date(2026, 11, 30), notes="Old notes")
        newer = item("new", "Weekly review", day=TODAY, notes="New notes")
        self.fake.rows.extend([older, newer])
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        self.apply(ck_result([]))
        self.assertNotIn(newer, self.fake.rows)
        self.assertIn(older, self.fake.rows)
        self.assertEqual((older["date"], older["notes"], older["completed"]),
                         (TODAY.isoformat(), "Old notes\n(moved from 11/30)\n(moved from 12/1)", False))
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "2026-12-02\tWeekly review\tNew notes\tChess training\tnew\n")
        self.assertIn(f"deleted: 1 undone daily item(s), backup {self.backup}", self.logged)

    def test_apply_plan_uses_the_weekly_check_carried_to_monday(self):
        monday = datetime.date(2026, 12, 7)
        carried = item("carried", "Weekly check", datetime.date(2026, 12, 6), notes="Sunday notes")
        upcoming = item("upcoming", "Weekly review", datetime.date(2026, 12, 13), notes="Next week")
        self.fake.rows.extend([upcoming, carried])
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-12-05"})
        self.apply(dict(ck_result([]), at="2026-12-07T03:05:00+09:00"), today=monday.isoformat())
        self.assertEqual((carried["date"], carried["notes"]), ("2026-12-07", "Sunday notes\n(moved from 12/6)"))

        cd.report_health(monday, [(None, "attack pool: held round")], False, self.plan, CONFIG, source="apply_plan")
        self.assertEqual(carried["notes"], "Sunday notes\n(moved from 12/6)\n\n[Problem · 12/7]\n"
                         "· Chess King attack pool: Review the affected attack rounds at the weekly check (held round)")
        self.assertEqual(upcoming["notes"], "Next week")

    def test_shifted_stream_keeps_its_contents_and_backs_up_the_removed_row(self):
        past = dict(item("past", "Video: first", notes="First notes"), list="Videos")
        holder = dict(item("holder", "Video: second", day=TODAY, notes="Second notes"), list="Videos")
        self.fake.rows.extend([past, holder])
        self.folder.mkdir()
        previous = "2026-12-01\tVideo: earlier\tEarlier notes\tVideos\n"
        self.moved_backup.write_text(previous, encoding="utf-8")
        self.apply(ck_result([]))
        self.assertNotIn(past, self.fake.rows)
        self.assertEqual((holder["title"], holder["notes"], holder["completed"]),
                         ("Video: first", "First notes\n(moved from 12/1)", False))
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["carry"]["commute_video"],
                         [{"name": "Video: second", "body": "Second notes"}])
        self.assertEqual(set(self.folder.iterdir()), {self.moved_backup})
        self.assertEqual(self.moved_backup.read_text(encoding="utf-8"), previous + "2026-12-01\tVideo: first\tFirst notes\tVideos\tpast\n")
        self.assertIn(f"shift: backup {self.moved_backup} for 1 moved item(s)", self.logged)
        self.assertIn("deleted: none", self.logged)

    def test_failed_backup_prevents_the_update_and_keeps_the_day_retryable(self):
        self.add_daily_rows()
        self.folder.touch()
        before = [dict(row) for row in self.fake.rows]
        with self.assertRaises(OSError):
            cd.close(argparse.Namespace(ck=self.path("missing.json"), dry_run=False), TODAY, self.plan, CONFIG)
        self.assertEqual(self.fake.rows, before)
        self.assertEqual({cmd for cmd, _ in self.fake.commands}, {"show"})
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], "2026-11-30")

    def test_archive_failure_keeps_the_unclosed_day_for_retry(self):
        self.add_daily_rows()
        before = [dict(row) for row in self.fake.rows]
        with mock.patch.object(cd, "fetch_rapid_games", side_effect=OSError("offline")):
            cd.close(argparse.Namespace(ck=self.path("missing.json"), dry_run=False), TODAY, self.plan, CONFIG)
        self.assertEqual(self.fake.rows, before)
        self.assertFalse(self.folder.exists())
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], "2026-11-30")

    def test_failed_and_missing_modes_keep_all_their_open_items(self):
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        self.board.failures["threats"] = RuntimeError("board unavailable")
        del self.board.answers["safety"]
        self.board.answers["deck"] = FakeBoard().answers["deck"]
        protected = [item("first", "Threat quiz x10", day=datetime.date(2026, 11, 30)), item("alias", "Threat quiz (old name)"),
                     item("missing", "Safety check x10")]
        before = [dict(row) for row in protected]
        deck = item("deck", "Mistake review")
        self.fake.rows.extend(protected + [deck, item("scan", "Forcing scan ×10")])
        self.apply(ck_result([]))
        self.assertEqual([r for r in self.fake.rows if r["id"] in {"first", "alias", "missing"}], before)
        self.assertTrue(deck["completed"])
        self.assertIn("left open: 3 (readout failed)", self.logged)
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tForcing scan ×10\tlink\tChess training\tscan\n")

    def test_half_share_deletes_three_of_ten_and_checks_five_of_ten(self):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=0.5))
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        earlier = datetime.date(2026, 11, 30)
        docs = {str(n): {"history": [safety_attempt(f"{day}T09:00:00Z", "safe", "safe")
                                     for day in ([earlier, DAY] if n < 3 else [DAY])]} for n in range(5)}
        self.board.put("safety", [], docs, {earlier.isoformat(): 10, DAY.isoformat(): 10})
        three = item("three", "Safety check x10", day=earlier)
        five = item("five", "Safety check x10")
        self.fake.rows.extend([three, five])
        self.apply(ck_result([]))
        self.assertNotIn(three, self.fake.rows)
        self.assertEqual((self.folder / "2026-11-30.tsv").read_text(encoding="utf-8"),
                         "2026-11-30\tSafety check x10\tlink\\n\\n[Progress · 11/30]\\n3 answered · right first try 3/3 "
                         "(unsafe 0/0, flagged 0/0 · safe 3/3) · false alarms 0 · median 10 s/card\tChess training\tthree\n")
        self.assertTrue(five["completed"])
        self.assertIn("[Result · 12/1 partial · auto-checked]\n5 answered", five["notes"])
        self.assertFalse(self.backup.exists())

    def deck_with_answers(self, answered, minimum):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=minimum))
        docs = {f"card-{n}": {"history": [deck_attempt("2026-12-01T09:00:00Z", True)]} for n in range(answered)}
        self.board.put("deck", [], docs, {DAY.isoformat(): {"due": 4, "new": 6}})
        puzzle = dict(item("deck", "Mistake review", notes="Owner notes"), list="Puzzles")
        self.fake.rows.append(puzzle)
        return puzzle

    def test_full_share_backs_up_six_of_ten_and_counts_one_partial(self):
        puzzle = self.deck_with_answers(6, 1.0)
        self.fake.rows.append(dict(item("review", "Old recap", notes=""), list="Games"))
        score = "6 answered of 10 (4 due + 6 new) · right first try 6/6 · median 8 s/card"
        expected = (f"2026-12-01\tMistake review\tOwner notes\\n\\n[Progress · 12/1]\\n{score}\tPuzzles\tdeck\n"
                    "2026-12-01\tOld recap\t\tGames\treview\n")
        report = f"deleted: 2 undone daily item(s) (1 partial), backup {self.backup}"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.apply(ck_result([]), dry_run=True)
        self.assertIn(f"would append to {self.backup}\n{expected}", out.getvalue())
        self.assertIn(report, out.getvalue().splitlines())
        self.assertFalse(self.folder.exists())

        def check_before_delete(command, *names, stdin=None):
            if command == "update":
                self.assertEqual(json.loads(stdin), [{"id": "deck", "delete": True}, {"id": "review", "delete": True}])
                self.assertEqual((puzzle["completed"], puzzle["notes"]), (False, "Owner notes"))
                self.assertEqual(self.backup.read_text(encoding="utf-8"), expected)
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", check_before_delete):
            self.apply(ck_result([]))
        self.assertNotIn(puzzle, self.fake.rows)
        self.assertIn(report, self.logged)
        with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
            restore_items.main([str(self.backup), "--apply"])
        restored, = [row for row in self.fake.rows if row["title"] == "Mistake review"]
        self.assertEqual((restored["completed"], restored["notes"]), (False, f"Owner notes\n\n[Progress · 12/1]\n{score}"))

    def test_full_share_checks_ten_of_ten_with_done_result(self):
        puzzle = self.deck_with_answers(10, 1.0)
        self.apply(ck_result([]))
        self.assertTrue(puzzle["completed"])
        self.assertEqual(puzzle["notes"], "Owner notes\n\n[Result · 12/1 done · auto-checked]\n"
                         "10 answered of 10 (4 due + 6 new) · right first try 10/10 · median 8 s/card")
        self.assertIn("deleted: none", self.logged)
        self.assertFalse(self.folder.exists())

    def test_zero_share_checks_six_of_ten_with_partial_result(self):
        puzzle = self.deck_with_answers(6, 0)
        self.apply(ck_result([]))
        self.assertTrue(puzzle["completed"])
        self.assertEqual(puzzle["notes"], "Owner notes\n\n[Result · 12/1 partial · auto-checked]\n"
                         "6 answered of 10 (4 due + 6 new) · right first try 6/6 · median 8 s/card")
        self.assertIn("deleted: none", self.logged)
        self.assertFalse(self.folder.exists())

    def test_owner_edit_excludes_partial_from_backup_and_count(self):
        puzzle = self.deck_with_answers(6, 1.0)
        self.fake.rows.append(item("review", "Old recap"))

        def edit_puzzle(months, user):
            puzzle["notes"] = "Edited during the close"
            return []

        with mock.patch.object(cd, "fetch_rapid_games", edit_puzzle):
            self.apply(ck_result([]))
        self.assertIn(puzzle, self.fake.rows)
        self.assertEqual((puzzle["completed"], puzzle["notes"]), (False, "Edited during the close"))
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tOld recap\tlink\tChess training\treview\n")
        self.assertIn("skipped: 1 item(s) changed during the close", self.logged)
        self.assertIn(f"deleted: 1 undone daily item(s), backup {self.backup}", self.logged)

    def test_before_three_apply_keeps_the_training_day_in_progress(self):
        previous = item("previous", "Old recap", day=datetime.date(2026, 11, 30))
        current = item("current", "Old recap")
        self.fake.rows.extend([previous, current])
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        moment = datetime.datetime(2026, 12, 2, 1, 30, tzinfo=ZONE)
        with mock.patch.object(cd.datetime, "datetime", wraps=datetime.datetime) as clock:
            clock.now.return_value = moment
            self.apply(ck_result([]), today=None)
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], "2026-11-30")
        self.assertIn(current, self.fake.rows)
        self.assertNotIn(previous, self.fake.rows)
        self.assertFalse(self.backup.exists())

    def test_deck_share_uses_due_plus_new_and_preserves_hand_ticks_below_threshold(self):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=0.5))
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-28"})
        days = [datetime.date(2026, 11, 29), datetime.date(2026, 11, 30), DAY]
        history = [deck_attempt(f"{day}T09:00:00Z", True) for day in days]
        self.board.put("deck", [], {"card": {"history": history}},
                       {days[0].isoformat(): {"due": 1, "new": 1}, days[1].isoformat(): {"due": 1, "new": 9}})
        partial, ticked, missing = [item(str(day), "Mistake review", day=day, completed=(day == days[1])) for day in days]
        self.fake.rows.extend([partial, ticked, missing])
        self.apply(ck_result([]))
        self.assertIn("[Result · 11/29 partial · auto-checked]\n1 answered of 2", partial["notes"])
        self.assertIn("(ticked by hand)\n1 answered of 10", ticked["notes"])
        self.assertIn(missing, self.fake.rows)
        self.assertEqual((missing["completed"], missing["notes"]), (False, "link"))
        self.assertFalse(self.folder.exists())
        self.assertIn("left open: 1 (no queue size)", self.logged)

    def test_full_share_keeps_an_answered_deck_without_a_queue_and_deletes_a_known_three_of_ten(self):
        missing = self.deck_with_answers(3, 1.0)
        before = dict(missing)
        earlier = datetime.date(2026, 11, 30)
        cd.save_json(cd.STATE_PATH, {"closed_through": "2026-11-29"})
        deck = self.board.answers["deck"]
        deck["queue"] = {earlier.isoformat(): {"due": 4, "new": 6}}
        for doc in deck["docs"].values():
            doc["history"].append(deck_attempt("2026-11-30T09:00:00Z", True))
        known = dict(item("known", "Mistake review", day=earlier), list="Puzzles")
        self.fake.rows.append(known)
        self.apply(ck_result([]))
        self.assertEqual([row for row in self.fake.rows if row["list"] == "Puzzles"], [before])
        backup = self.folder / "2026-11-30.tsv"
        self.assertEqual(set(self.folder.iterdir()), {backup})
        self.assertEqual(backup.read_text(encoding="utf-8"),
                         "2026-11-30\tMistake review\tlink\\n\\n[Progress · 11/30]\\n3 answered of 10 (4 due + 6 new) · "
                         "right first try 3/3 · median 8 s/card\tPuzzles\tknown\n")
        self.assertIn("left open: 1 (no queue size)", self.logged)
        self.assertIn(f"deleted: 1 undone daily item(s) (1 partial), backup {backup}", self.logged)

    def test_full_share_records_a_hand_ticked_deck_without_a_queue(self):
        puzzle = self.deck_with_answers(3, 1.0)
        puzzle["completed"] = True
        self.board.answers["deck"]["queue"] = {}
        self.apply(ck_result([]))
        self.assertIn(puzzle, self.fake.rows)
        self.assertTrue(puzzle["completed"])
        self.assertEqual(puzzle["notes"], "Owner notes\n\n[Result · 12/1 auto-checked] (ticked by hand)\n"
                         "3 answered (no queue for 12/1) · right first try 3/3 · median 8 s/card")
        self.assertIn("puzzles: 2026-12-01..2026-12-01 checked (1 ticked)", self.logged)

    def test_zero_share_completes_the_same_three_answers_without_a_queue(self):
        puzzle = self.deck_with_answers(3, 0)
        self.board.answers["deck"]["queue"] = {}
        self.apply(ck_result([]))
        self.assertIn(puzzle, self.fake.rows)
        self.assertTrue(puzzle["completed"])
        self.assertEqual(puzzle["notes"], "Owner notes\n\n[Result · 12/1 partial · auto-checked]\n"
                         "3 answered (no queue for 12/1) · right first try 3/3 · median 8 s/card")
        self.assertFalse(self.folder.exists())

    def test_fresh_read_skips_ticked_edited_rescheduled_and_missing_items(self):
        rows = [item(key, "Old recap") for key in ("tick", "title", "notes", "date", "gone", "unchanged")]
        weekly = item("weekly", "Weekly check", notes="My notes")
        target = item("target", "Weekly review", day=TODAY)
        stream = dict(item("stream", "Video: first"), list="Videos")
        holder = dict(item("holder", "Video: second", day=TODAY), list="Videos")
        ahead = dict(item("king", "Chess King: Mixed defense 2 tasks", day=TODAY), list="Chess King")
        self.fake.rows.extend(rows + [weekly, target, stream, holder, ahead])
        shows = 0

        def edit_between_reads(command, *names, stdin=None):
            nonlocal shows
            if command == "show":
                shows += 1
                if shows == 2:
                    rows[0]["completed"] = True
                    rows[1]["title"] = "Edited title"
                    rows[2]["notes"] = "Edited notes"
                    rows[3]["date"] = TODAY.isoformat()
                    self.fake.rows.remove(rows[4])
                    weekly["notes"] = "New owner notes"
                    stream["completed"] = True
                    ahead["notes"] = "New round notes"
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", edit_between_reads), \
             mock.patch.object(cd, "shift_streams", wraps=cd.shift_streams) as shift, \
             mock.patch.object(cd, "settle_undone", wraps=cd.settle_undone) as settle:
            self.apply(ck_result([solve(970306, 1), solve(970307, 1)]))
        shift.assert_called_once()
        settle.assert_called_once()
        self.assertTrue(all(row in self.fake.rows for row in rows[:4] + [weekly, target, stream, holder]))
        self.assertEqual((rows[0]["completed"], rows[1]["title"], rows[2]["notes"], rows[3]["date"]),
                         (True, "Edited title", "Edited notes", TODAY.isoformat()))
        self.assertEqual((ahead["date"], ahead["notes"], ahead["completed"]), (TODAY.isoformat(), "New round notes", False))
        self.assertEqual([r["id"] for r in self.fake.rows if r["list"] == "Chess King"], ["king"])
        self.assertEqual((weekly["date"], weekly["notes"], holder["title"]), (DAY.isoformat(), "New owner notes", "Video: second"))
        self.assertEqual(set(self.folder.iterdir()), {self.backup})
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "2026-12-01\tOld recap\tlink\tChess training\tunchanged\n")
        self.assertIn("skipped: 8 item(s) changed during the close", self.logged)
        self.assertIn(f"deleted: 1 undone daily item(s), backup {self.backup}", self.logged)

    def test_retry_after_failed_update_and_restore_deduplicate_by_original_id(self):
        daily = self.add_daily_rows()
        self.fake.rows.extend([dict(item("copy", "Old recap", notes=""), list="Games"),
                               dict(item("past", "Video: first"), list="Videos")])
        daily += "2026-12-01\tOld recap\t\tGames\tcopy\n"
        moved = "2026-12-01\tVideo: first\tlink\tVideos\tpast\n"
        args = argparse.Namespace(ck=self.path("missing.json"), dry_run=False)

        def fail_update(command, *names, stdin=None):
            if command == "update":
                self.assertEqual(self.backup.read_text(encoding="utf-8"), daily)
                self.assertEqual(self.moved_backup.read_text(encoding="utf-8"), moved)
                raise RuntimeError("made-up update failure")
            return self.fake.run(command, *names, stdin=stdin)

        with mock.patch.object(cd, "run_reminders", fail_update), self.assertRaisesRegex(RuntimeError, "update failure"):
            cd.close(args, TODAY, self.plan, CONFIG)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cd.close(argparse.Namespace(ck=args.ck, dry_run=True), TODAY, self.plan, CONFIG)
        self.assertNotIn("would append", out.getvalue())
        cd.close(args, TODAY, self.plan, CONFIG)
        self.assertEqual(self.backup.read_text(encoding="utf-8"), daily)
        self.assertEqual(self.moved_backup.read_text(encoding="utf-8"), moved)
        for path, rows in ((self.backup, daily), (self.moved_backup, moved)):
            with path.open("a", encoding="utf-8") as duplicate:
                duplicate.write(rows)
            with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
                restore_items.main([str(path), "--apply"])
        self.assertEqual(len(self.fake.added), 6)
        self.assertEqual([title for _, title, _ in self.fake.added].count("Old recap"), 2)
        self.assertEqual([title for _, title, _ in self.fake.added].count("Video: first"), 1)

    def test_weekly_target_edited_between_reads_keeps_both_sets_of_notes(self):
        carried = item("old", "Weekly check", notes="Older notes")
        target = item("new", "Weekly review", day=TODAY, notes="Template notes")
        self.fake.rows.extend([carried, target])

        def edit_target(months, user):
            target["notes"] = "Owner edited the target"
            return []

        with mock.patch.object(cd, "fetch_rapid_games", edit_target):
            self.apply(ck_result([]))
        self.assertIn(target, self.fake.rows)
        self.assertEqual((carried["date"], carried["notes"], target["notes"]), (DAY.isoformat(), "Older notes", "Owner edited the target"))
        self.assertFalse(self.folder.exists())
        self.assertIn("skipped: 1 item(s) changed during the close", self.logged)

    def test_restore_previews_and_adds_only_daily_rows_after_a_stream_move(self):
        tsv = self.add_daily_rows()
        fields = ("date", "title", "notes", "list", "completed")
        original = sorted(tuple(row[key] for key in fields) for row in self.fake.rows[-4:])
        self.fake.rows.extend([dict(item("past", "Video: first", notes="First notes"), list="Videos"),
                               dict(item("holder", "Video: second", day=TODAY), list="Videos")])
        self.apply(ck_result([]))
        self.assertEqual(set(self.folder.iterdir()), {self.backup, self.moved_backup})
        self.assertEqual(self.backup.read_text(encoding="utf-8"), tsv)
        self.assertEqual(self.moved_backup.read_text(encoding="utf-8"), "2026-12-01\tVideo: first\tFirst notes\tVideos\tpast\n")
        self.fake.commands.clear()
        with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                restore_items.main([str(self.backup)])
            self.assertEqual(out.getvalue().splitlines(), [line.rsplit("\t", 1)[0] for line in tsv.splitlines()])
            self.assertEqual(self.fake.commands, [])
            restore_items.main([str(self.backup), "--apply"])
        self.assertEqual([(cmd, names[0]) for cmd, names in self.fake.commands], [("add", LISTS["general"]), ("add", LISTS["general"])])
        self.assertEqual(sorted(tuple(row[key] for key in fields) for row in self.fake.rows[-4:]), original)
        self.assertEqual([(r["id"], r["date"], r["title"]) for r in self.fake.rows if r["list"] == "Videos"],
                         [("holder", TODAY.isoformat(), "Video: first")])

    def test_restore_rejects_a_bad_later_row_before_any_add(self):
        path = self.path("restore.tsv")
        with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
            for row in ("2026-12-01\tG\tN\tPrivate\tid", "2026-12-01\tG\tN\tUnrelated\tid", "invalid\tG\tN\tGames\tid",
                        "2026-12-01\tG\tN", "2026-12-01\tG\tN\tGames\t", "2026-12-01\tG\tN\tGames\tid\textra"):
                with self.subTest(row=row):
                    Path(path).write_text("2026-12-01\tG\tN\tGames\n" + row, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        restore_items.main([path, "--apply"])
        self.assertEqual(self.fake.commands, [])

    def test_restore_accepts_legacy_rows_and_checks_the_created_count(self):
        path = Path(self.path("mixed.tsv"))
        path.write_text("2026-12-01\tOld review\tReview notes\tGames\n"
                        "2026-12-01\tNew review\tNew notes\tGames\treview\n", encoding="utf-8")
        with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
            with mock.patch.object(add_days, "run_reminders", return_value="only-one"):
                with self.assertRaisesRegex(RuntimeError, "add created 1 of 2 items"):
                    restore_items.main([str(path), "--apply"])
            restore_items.main([str(path), "--apply"])
        self.assertEqual([title for _, title, _ in self.fake.added], ["Old review", "New review"])

    def test_protected_plan_list_stops_close_and_restore_before_any_reminders_call(self):
        plan = dict(self.plan, protected_lists=["Games"])
        cd.save_json(cd.PLAN_PATH, plan)
        with self.assertRaisesRegex(RuntimeError, "protected list"):
            cd.close(argparse.Namespace(ck=self.path("missing.json"), dry_run=False), TODAY, plan, CONFIG)
        with mock.patch.object(restore_items, "PLAN_PATH", cd.PLAN_PATH):
            with self.assertRaisesRegex(RuntimeError, "protected list"):
                restore_items.main([str(self.backup), "--apply"])
        self.assertEqual(self.fake.commands, [])

    def test_a_plan_that_names_a_protected_list_is_refused_before_any_read(self):
        plan = dict(self.plan, protected_lists=["Puzzles"])
        cd.save_json(cd.PLAN_PATH, plan)
        with mock.patch.object(add_days, "PLAN_PATH", cd.PLAN_PATH), mock.patch.object(add_days, "STATE_PATH", cd.STATE_PATH):
            with self.assertRaisesRegex(RuntimeError, "protected list"):
                add_days.main()
        with self.assertRaisesRegex(RuntimeError, "protected list"):
            cd.prepare(argparse.Namespace(full=True, misses=False))
        with self.assertRaisesRegex(RuntimeError, "protected list"):
            add_days.add_items(plan, [(DAY.isoformat(), "Sample", "", "Puzzles")])
        self.assertEqual(self.fake.commands, [])

    def test_a_row_outside_the_plan_never_reaches_the_cli(self):
        with self.assertRaisesRegex(ValueError, "outside the plan"):
            add_days.add_items(self.plan, [(DAY.isoformat(), "Sample", "", "Private")])
        self.assertEqual(self.fake.commands, [])


class BoardDrillsTest(FakeCloseTestCase):
    def setUp(self):
        super().setUp()
        self.plan = dict(BOARD_PLAN, horizon_days=2)
        cd.save_json(cd.PLAN_PATH, self.plan)
        self.board.answers.update(FakeBoard().answers)
        at = "2026-12-01T09:00:00Z"
        self.board.put("scan", [], {"a": {"history": [scan_attempt(at, "no_tactic", "no_tactic")]}}, {str(DAY): 1})
        self.board.put("safety", [], {"b": {"history": [safety_attempt(at, "safe", "safe")]}}, {str(DAY): 1})
        endgame = {"at": at, "ok": True, "goal": "draw", "secs": 37}
        reply = {"at": at, "ok": False, "kind": "reply", "answer": "b1a3", "expected": "b1c3", "secs": 4}
        self.board.put("endgame", [], {"e": {"history": [endgame]}}, {str(DAY): 1})
        self.board.put("lines", [], {"l": {"history": [reply]}}, {str(DAY): 1})
        self.puzzle = dict(item("board", "Chess Coach Board drills"), list="Puzzles")
        self.fake.rows.append(self.puzzle)
        self.backup = Path(cd.DELETED_DIR) / "2026-12-01.tsv"
        self.lines = [
            "Threats: " + THREATS_DONE.split("\n")[1],
            "Tactic or not?: 1 answered of 1 served · right first try 1/1 (tactic 0/0, called 0/0 · no tactic 1/1) · false alarms 0 · median 20 s/card",
            "Safety: 1 answered of 1 served · right first try 1/1 (unsafe 0/0, flagged 0/0 · safe 1/1) · false alarms 0 · median 10 s/card",
            "From your games: " + DECK_DONE.split("\n")[1],
            "Endgames: 1 answered of 1 served · " + DrillCloseTest.ENDGAME_ONE,
            "Line vision: 1 answered of 1 served · " + DrillCloseTest.LINES_ONE,
        ]

    def test_all_six_done_write_one_ordered_result(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n" + "\n".join(self.lines))
        self.assertIn("puzzles 12/1 Chess Coach Board drills -> done", out.getvalue().splitlines())
        self.assertIn("puzzles: 2026-12-01..2026-12-01 checked (1 done)", self.logged)

    def test_unstarted_endgames_prevent_completion(self):
        self.board.put("endgame", [], {}, {str(DAY): 3})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("Endgames: not started", self.backup.read_text(encoding="utf-8"))

    def test_one_endgame_still_requires_the_two_card_goal(self):
        self.board.answers["endgame"]["queue"][str(DAY)] = 2
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertIn("Endgames: 1 answered of 2 served", self.backup.read_text(encoding="utf-8"))

    def test_three_endgames_require_all_three_answers(self):
        endgame = self.board.answers["endgame"]
        endgame["queue"][str(DAY)] = 3
        endgame["docs"]["e2"] = {"history": [{"at": "2026-12-01T18:01:00", "ok": False, "goal": "win", "secs": 38}]}
        ops, progress = {}, {}
        cd.check_puzzles(self.plan, {"closed_through": "2026-11-30"}, [self.puzzle], ops, TODAY, cd.settings(self.plan),
                         puzzle_progress=progress)
        self.assertEqual(ops, {})
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))
        self.assertIn("Endgames: 2 answered of 3 served", progress["board"])

        endgame["docs"]["e3"] = {"history": [{"at": "2026-12-01T18:02:00", "ok": True, "goal": "draw", "secs": 39}]}
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.lines[4] = "Endgames: 3 answered of 3 served · right first try 2/3 (win 0/1 · draw 2/2) · median 38 s/card"
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n" + "\n".join(self.lines))

    def test_no_endgames_or_lines_due_counts_as_nothing_to_do(self):
        for mode in ("endgame", "lines"):
            self.board.put(mode, [], {}, {str(DAY): 0})
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.lines[4:] = ["Endgames: no cards served", "Line vision: no cards served"]
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n" + "\n".join(self.lines))

    def test_unstarted_lines_prevent_completion_with_an_empty_endgame_queue(self):
        self.board.put("endgame", [], {}, {str(DAY): 0})
        self.board.put("lines", [], {}, {str(DAY): 1})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("Endgames: no cards served\\nLine vision: not started", self.backup.read_text(encoding="utf-8"))

    def test_unstarted_endgames_and_lines_are_both_listed(self):
        for mode in ("endgame", "lines"):
            self.board.put(mode, [], {}, {str(DAY): 10})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("Endgames: not started\\nLine vision: not started", self.backup.read_text(encoding="utf-8"))

    def test_missing_lines_day_is_not_an_empty_queue(self):
        self.board.put("lines", [], {}, {str(TODAY): 0})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertIn("Line vision: not started", self.backup.read_text(encoding="utf-8"))

    def test_missing_endgame_day_keeps_the_ten_card_goal(self):
        docs = {str(n): {"history": [{"at": f"2026-12-01T18:{n:02d}:00", "ok": True, "goal": "win"}]} for n in range(10)}
        last = docs.pop("9")
        self.board.put("endgame", [], docs, {})
        ops, progress = {}, {}
        cd.check_puzzles(self.plan, {"closed_through": "2026-11-30"}, [self.puzzle], ops, TODAY, cd.settings(self.plan),
                         puzzle_progress=progress)
        self.assertEqual(ops, {})
        self.assertIn("Endgames: 9 answered · right first try 9/9", progress["board"])
        docs["9"] = last
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.assertIn("Endgames: 10 answered · right first try 10/10", self.puzzle["notes"])

    def test_short_scan_is_deleted_with_all_six_progress_lines(self):
        self.board.answers["scan"]["queue"][str(DAY)] = 2
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.lines[1] = self.lines[1].replace("of 1 served", "of 2 served")
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "2026-12-01\tChess Coach Board drills\tlink\\n\\n[Progress · 12/1]\\n"
                         + "\\n".join(self.lines) + "\tPuzzles\tboard\n")

    def test_partial_requires_every_nonempty_part_to_reach_the_share(self):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=0.5))
        self.board.answers["scan"]["queue"][str(DAY)] = 2
        self.board.put("safety", [], {}, {str(DAY): 0})
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.assertIn("[Result · 12/1 partial · auto-checked]", self.puzzle["notes"])
        self.assertIn("Safety: no cards served", self.puzzle["notes"])

    def test_empty_deck_counts_as_nothing_to_do(self):
        self.board.put("deck", [], {}, {str(DAY): {"due": 0, "new": 0}})
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.lines[3] = "From your games: no cards due"
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n" + "\n".join(self.lines))

    def test_new_cards_without_due_cards_prevent_completion(self):
        self.board.put("deck", [], {}, {str(DAY): {"due": 0, "new": 2}})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("From your games: not started", self.backup.read_text(encoding="utf-8"))

    def test_one_threat_answer_counts_even_with_zero_queues(self):
        self.board.put("threats", [], {"t": self.board.doc("threats", "thr-900000000001-17")}, {str(DAY): 0})
        for mode in ("scan", "safety", "endgame", "lines"):
            self.board.put(mode, [], {}, {str(DAY): 0})
        self.board.put("deck", [], {}, {str(DAY): {"due": 0, "new": 0}})
        self.apply(ck_result([]))
        self.assertTrue(self.puzzle["completed"])
        self.assertIn("[Result · 12/1 done · auto-checked]\nThreats: 1 answered", self.puzzle["notes"])

    def test_unopened_deck_prevents_completion(self):
        self.board.put("deck", [], {})
        self.apply(ck_result([]))
        self.assertFalse(self.puzzle["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("From your games: not started", self.backup.read_text(encoding="utf-8"))

    def test_unopened_quiz_prevents_even_partial_completion(self):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=0.5))
        self.board.put("scan", [], {})
        self.apply(ck_result([]))
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertIn("Tactic or not?: not started", self.backup.read_text(encoding="utf-8"))

    def test_empty_queues_alone_do_not_earn_a_tick_or_progress(self):
        for mode in ("threats", "scan", "safety", "endgame", "lines"):
            self.board.put(mode, [], {}, {str(DAY): 0})
        self.board.put("deck", [], {}, {str(DAY): {"due": 0, "new": 0}})
        self.apply(ck_result([]))
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tChess Coach Board drills\tlink\tPuzzles\tboard\n")

    def test_empty_queues_do_not_earn_partial_credit(self):
        cd.save_json(cd.PLAN_PATH, dict(self.plan, partial_min_share=0.5))
        for mode in ("threats", "scan", "safety", "endgame", "lines"):
            self.board.put(mode, [], {}, {str(DAY): 0})
        self.board.put("deck", [], {}, {str(DAY): {"due": 0, "new": 0}})
        self.apply(ck_result([]))
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tChess Coach Board drills\tlink\tPuzzles\tboard\n")

    def test_failed_part_keeps_the_item_open(self):
        self.board.failures["scan"] = ValueError("offline")
        self.apply(ck_result([]))
        self.assertIn("puzzles: scan unavailable (offline)", self.logged)
        self.assertIn("left open: 1 (readout failed)", self.logged)
        self.assertIn(self.puzzle, self.fake.rows)
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))

    def test_failed_endgame_keeps_the_item_open(self):
        self.board.failures["endgame"] = ValueError("offline")
        health = self.apply(ck_result([]))
        self.assertIn("puzzles: endgame unavailable (offline)", self.logged)
        self.assertIn("left open: 1 (readout failed)", self.logged)
        self.assertEqual([problem["step"] for problem in health["problems"]], ["Board puzzle answers"])
        self.assertEqual(cd.load_json(cd.STATE_PATH, {})["closed_through"], str(DAY))
        self.assertIn(self.puzzle, self.fake.rows)
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))

    def test_missing_lines_keeps_the_item_open(self):
        del self.board.answers["lines"]
        health = self.apply(ck_result([]))
        self.assertIn("puzzles: lines unavailable (not on the board yet)", self.logged)
        self.assertIn("left open: 1 (readout failed)", self.logged)
        self.assertEqual(health["problems"], [])
        self.assertIn(self.puzzle, self.fake.rows)
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))

    def test_missing_mode_skips_the_board_even_for_a_hand_tick(self):
        del self.board.answers["deck"]
        self.puzzle["completed"] = True
        old = item("old", "Mistake review", completed=True)
        self.fake.rows.append(old)
        self.apply(ck_result([]))
        self.assertIn("puzzles: deck unavailable (not on the board yet)", self.logged)
        self.assertEqual(self.puzzle["notes"], "link")
        self.assertIn("(ticked by hand)", old["notes"])
        self.assertEqual(self.logged.count("puzzles: deck unavailable (not on the board yet)"), 1)

    def test_answers_without_a_deck_target_leave_the_item_open(self):
        self.board.answers["deck"]["queue"] = {}
        self.apply(ck_result([]))
        self.assertIn("puzzles: 2026-12-01..2026-12-01 checked (1 no_target)", self.logged)
        self.assertIn("left open: 1 (no queue size)", self.logged)
        self.assertIn(self.puzzle, self.fake.rows)
        self.assertEqual((self.puzzle["completed"], self.puzzle["notes"]), (False, "link"))

    def test_hand_tick_keeps_the_part_lines(self):
        self.puzzle["completed"] = True
        old = dict(item("old", "Threat quiz ×10"), list="Puzzles")
        self.fake.rows.append(old)
        self.board.put("safety", [], {}, {str(DAY): 10})
        self.apply(ck_result([]))
        self.lines[2] = "Safety: not started"
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 auto-checked] (ticked by hand)\n" + "\n".join(self.lines))
        self.assertTrue(old["completed"])
        self.assertEqual(old["notes"], "link\n\n" + THREATS_DONE)

    def test_open_item_with_existing_result_is_deleted_like_per_drill_items(self):
        self.puzzle["notes"] = "link\n\n[Result · 12/1 done · auto-checked]\nold"
        before = dict(self.puzzle)
        self.apply(ck_result([]))
        self.assertEqual(self.puzzle, before)
        self.assertNotIn(before, self.fake.rows)
        self.assertIn("puzzles: 2026-12-01..2026-12-01 checked (1 already)", self.logged)
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "2026-12-01\tChess Coach Board drills\tlink\\n\\n[Result · 12/1 done · auto-checked]\\nold\tPuzzles\tboard\n")

    def test_first_by_slot_is_ticked_and_duplicate_deleted(self):
        paused = dict(self.puzzle, id="paused", notes="link\n\n[Paused · 12/1] held", completed=True)
        first = dict(self.puzzle, id="first")
        self.fake.rows.extend([paused, first])
        cd.save_json(cd.SLOTS_PATH, {"paused": 0, "first": 1, "board": 2})
        self.apply(ck_result([]))
        self.assertTrue(first["completed"])
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertNotIn("[Result", paused["notes"])
        self.assertEqual(self.backup.read_text(encoding="utf-8"), "2026-12-01\tChess Coach Board drills\tlink\tPuzzles\tboard\n")

    def test_no_answers_deletes_both_without_progress(self):
        for mode in self.board.answers:
            self.board.put(mode, [], {})
        other = dict(self.puzzle, id="other")
        self.fake.rows.append(other)
        self.apply(ck_result([]))
        self.assertNotIn(self.puzzle, self.fake.rows)
        self.assertNotIn(other, self.fake.rows)
        self.assertEqual(self.backup.read_text(encoding="utf-8"),
                         "".join(f"2026-12-01\tChess Coach Board drills\tlink\tPuzzles\t{key}\n" for key in ("board", "other")))

    def test_retired_items_and_two_board_days_share_each_readout(self):
        earlier = item("earlier", self.puzzle["title"], day=datetime.date(2026, 11, 30), completed=True)
        old = [item(str(n), slot["name"], completed=True) for n, slot in enumerate(BOARD_PLAN["paused_slots"])]
        # The separate Chess King deck export checks its own newly written cards after puzzle settlement.
        cd.check_puzzles(self.plan, {"closed_through": "2026-11-29"}, [earlier, self.puzzle] + old, {}, TODAY, cd.settings(self.plan))
        self.assertEqual(old[0]["notes"], "link\n\n" + THREATS_DONE)
        self.assertTrue(all("[Result · 12/1 done · auto-checked]" in row["notes"] for row in old))
        self.assertIn("[Result · 11/30", earlier["notes"])
        self.assertEqual(self.puzzle["notes"], "link\n\n[Result · 12/1 done · auto-checked]\n" + "\n".join(self.lines))
        self.assertEqual(Counter(self.board.calls), Counter(threats=1, scan=1, safety=1, deck=1, endgame=1, lines=1))

    def test_fill_adds_the_board_only_to_empty_dates(self):
        self.fake.rows = [item("g", "Rapid game 1", TODAY)]
        cd.fill_horizon(self.plan, {}, self.fake.rows[:], DAY, False, cd.settings(self.plan))
        self.assertEqual([(date, notes) for date, title, notes in self.fake.added if title == self.puzzle["title"]],
                         [("2026-12-03", self.plan["texts"]["board_drills"].replace("\n", "\\n"))])


def expanded_plan():
    # The example has short templates. Add full practice days for ordering, alias and weekday scenarios.
    plan = cd.load_json(EXAMPLE_PLAN, None)
    weekday, saturday, sunday = (plan["templates"][key] for key in ("weekday", "saturday", "sunday"))
    saturday.extend(weekday[2:])
    weekday.append({"queue": "weekday_lesson", "category": "study"})
    saturday.extend({"queue": queue, "category": "study"} for queue in ("sat_lesson", "sat_course") for _ in range(2))
    first = sunday.pop()
    for template in (weekday, saturday, sunday):
        template.extend(dict(first, name=f"Chess King 10 tasks {mark}") for mark in "①②③")
        template.append({"name": "Chess Coach Board drills", "body": "@board_drills", "category": "puzzles"})
        if template is sunday:
            template.append({"name": "Weekly check", "body": "@weekly_check", "category": "general"})
        template.append({"name": "Mate defense ×10", "aliases": ["Simple Defense mate ×10"], "body": "@ck_mate_defense",
                         "category": "puzzles", "weekdays": [0, 2, 4, 6]})
    return plan


class PlanFileTest(unittest.TestCase):
    CK_DAYS = [datetime.date(2026, 11, 30) + datetime.timedelta(days=n) for n in range(7)]
    CK_NAMES = [f"Chess King 10 tasks {mark}" for mark in "①②③"]

    def setUp(self):
        self.plan = expanded_plan()

    def test_example_fills_a_week_and_replaces_its_sunday_round(self):
        plan = cd.load_json(EXAMPLE_PLAN, None)
        config = cd.settings(plan)
        state = {}
        for day in self.CK_DAYS:
            rows = add_days.build_day(plan, state, day, config)
            self.assertTrue(all(row[2] and not row[2].startswith("@") for row in rows))
            self.assertEqual([row[1] for row in rows if row[3] == "Chess King"],
                             self.CK_NAMES[:1] if day.weekday() == 6 else [])
        self.assertEqual(cd.ck_filler(plan, state, config), (self.CK_NAMES[0], plan["texts"]["ck"]))
        self.assertEqual(state, {"commute_video": 2, "sat_book": 2, "sun_lesson": 1})

    def test_plan_requires_the_full_puzzle_target(self):
        self.assertEqual(cd.settings(self.plan)["partial_min_share"], 1.0)

    def test_board_drills_text_requires_all_six(self):
        lines = self.plan["texts"]["board_drills"].splitlines()
        self.assertIn("Do all six before Chess King.", lines[0])
        for index, name in enumerate(cd.BOARD_PARTS.values(), 1):
            self.assertTrue(lines[index].startswith(f"{index}. {name} → "), lines[index])
        self.assertEqual(lines[5:-1], [
            "5. Endgames → today's cards (up to 10). Play out each ending against the engine to keep the win or hold the draw.",
            "6. Line vision → today's cards (up to 10). Read the moves and picture the position. Tap the hanging piece, or tap the best move's start square and then its destination.",
        ])
        self.assertTrue(lines[-1].startswith("Why:"))

    def test_example_plan_has_no_daily_recaps(self):
        for template in self.plan["templates"].values():
            for slot in template:
                self.assertNotEqual(slot.get("body"), "@retry", slot)
                self.assertNotRegex(slot.get("name", ""), r"^(?:\(optional\) )?Review (?:game\b|that game$)")
        self.assertNotIn("retry", self.plan["texts"])
        self.assertIn("after going over the first two", self.plan["texts"]["game3"])

    def test_fill_keeps_every_surviving_row_at_its_new_slot(self):
        queues = self.plan["queues"]
        videos = [(entry["name"], 0) for entry in queues["commute_video"][0]["items"]]
        games = ["Rapid 15+10 · game 1", "Rapid 15+10 · game 2", "(optional) Rapid game 3"]
        puzzles = ["Chess Coach Board drills"]
        mate = ["Mate defense ×10"]
        fills = [
            games + [queues["weekday_lesson"][0]["name"]] + self.CK_NAMES + puzzles + mate,
            [entry["name"] for entry in queues["sat_book"][:2]] + games
            + [entry["name"] for queue in ("sat_lesson", "sat_course") for entry in queues[queue][:2]]
            + self.CK_NAMES + puzzles + mate,
            ["(optional) Rapid 15+10 game", queues["sun_lesson"][0]["name"]]
            + self.CK_NAMES + puzzles + ["Weekly check"] + mate,
        ]
        for day, titles in zip(self.CK_DAYS, [fills[0]] * 5 + fills[1:]):
            with self.subTest(day=day):
                rows = add_days.build_day(self.plan, {}, day, cd.settings(self.plan))
                self.assertEqual([(row[1], row[4]) for row in rows],
                                 videos + [(title, slot) for slot, title in enumerate(titles, 1)
                                           if title != mate[0] or day.weekday() in (0, 2, 4, 6)])
                self.assertEqual([row[2:4] for row in rows if row[1] == puzzles[0]],
                                 [(self.plan["texts"]["board_drills"], self.plan["lists"]["puzzles"])])

    def test_settle_keeps_legacy_reviews_without_a_backup(self):
        for completed, expected in [(True, []), (False, ["left open: 1 unknown item(s)"])]:
            with self.subTest(completed=completed):
                review = dict(item("review", "Review game 1", completed=completed, slot=2), list="Games")
                original = {"review": review.copy()}
                items, ops = [review], {}
                deleted, report = cd.settle_undone(self.plan, [DAY], items, ops, cd.settings(self.plan),
                                                   set(), {}, set(), set())
                self.assertEqual(report, expected)
                self.assertEqual(items, [original["review"]])
                self.assertEqual((ops, deleted), ({}, {}))
                self.assertEqual(cd.backup_deletions(ops, original, deleted, True, {}), ["deleted: none"])

    def test_done_ahead_enables_the_six_study_streams_and_defaults_to_no_streams(self):
        self.assertEqual(cd.settings(self.plan)["done_ahead_streams"],
                         ("commute_video", "weekday_lesson", "sat_lesson", "sat_course", "sat_book", "sun_lesson"))
        self.assertEqual(self.plan["markers"]["done_ahead"], ["Done ahead"])
        self.assertEqual(self.plan["markers"]["sun_lesson"], ["(optional) Lesson:"])
        self.assertEqual(cd.settings(PLAN)["done_ahead_streams"], ())

    def test_the_optional_lesson_prefix_selects_the_sunday_stream_on_every_day_of_the_week(self):
        config = cd.settings(self.plan)
        for offset in range(7):
            day = datetime.date(2026, 12, 7) + datetime.timedelta(days=offset)
            with self.subTest(day=day):
                self.assertEqual(cd.stream_of(item("optional", "(optional) Lesson: A", day), config), "sun_lesson")
                self.assertEqual(cd.stream_of(item("regular", "Lesson: A", day), config),
                                 "sat_lesson" if day.weekday() == 5 else "weekday_lesson")

    def test_sunday_weekly_marker_expands_to_the_configured_instruction(self):
        sunday = datetime.date(2026, 11, 29)
        names = cd.slot_title(self.plan, sunday, cd.WEEKLY_TEXT)
        self.assertIn("Weekly check", names)
        rows = add_days.build_day(self.plan, {}, sunday, cd.settings(self.plan))
        self.assertEqual([row[2] for row in rows if row[1] in names],
                         ["Look at this week's results and choose next week's lessons and rounds."])

    def test_lists_replace_the_single_list_and_every_slot_has_a_category(self):
        self.assertNotIn("list", self.plan)
        self.assertEqual(self.plan["group"], "Chess")
        self.assertEqual(
            self.plan["lists"],
            {"general": "Chess Training", "chess_king": "Chess King", "videos": "Videos", "study": "Study", "games": "Games", "puzzles": "Puzzles"},
        )
        self.assertFalse(set(self.plan["lists"].values()) & set(self.plan["protected_lists"]))
        for template in self.plan["templates"].values():
            for slot in template:
                self.assertIn(slot["category"], self.plan["lists"], slot)

    def test_slots_map_to_the_agreed_categories(self):
        by_body = {"@game": "games", "@game3": "games", "@ck": "chess_king", "@board_drills": "puzzles", "@ck_mate_defense": "puzzles"}
        by_queue = {"commute_video": "videos", "weekday_lesson": "study", "sat_lesson": "study", "sat_course": "study",
                    "sun_lesson": "study", "sat_book": "study"}
        for template in self.plan["templates"].values():
            for slot in template:
                if "queue" in slot:
                    self.assertEqual(slot["category"], by_queue[slot["queue"]], slot)
                elif slot["body"] in by_body:
                    self.assertEqual(slot["category"], by_body[slot["body"]], slot)
                else:
                    self.assertEqual((slot["name"], slot["category"]), ("Weekly check", "general"))

    def test_board_drills_replace_four_retired_slots_and_leave_mate_separate(self):
        threat = {"name": "Threat quiz ×10", "aliases": [], "body": "@threat_quiz", "category": "puzzles"}
        tactic = {"name": "Tactic or not? ×10", "aliases": ["Forcing scan ×10"], "body": "@forcing_scan", "category": "puzzles"}
        safety = {"name": "Safety check ×10", "body": "@safety_check", "category": "puzzles"}
        deck = {"name": "Mistake review", "aliases": [], "body": "@mistake_deck", "category": "puzzles"}
        board = {"name": "Chess Coach Board drills", "body": "@board_drills", "category": "puzzles"}
        mate = {"name": "Mate defense ×10", "aliases": ["Simple Defense mate ×10"], "body": "@ck_mate_defense",
                "category": "puzzles", "weekdays": [0, 2, 4, 6]}
        for name, template in self.plan["templates"].items():
            puzzles = [slot for slot in template if slot.get("category") == "puzzles"]
            self.assertEqual(puzzles, [board, mate], name)
            at = template.index(board)
            self.assertEqual(template[at - 1]["body"], "@ck", name)
            self.assertNotIn("@ck", [slot.get("body") for slot in template[at:]], name)
            self.assertEqual(template[-1], puzzles[-1], name)
        self.assertEqual(self.plan["paused_slots"], [threat, tactic, safety, deck])
        self.assertEqual(self.plan["markers"]["paused"], ["Paused"])
        config = cd.settings(self.plan)
        puzzle = item("board", board["name"])
        self.assertFalse(cd.is_chess_king(puzzle, config))
        self.assertIsNone(cd.stream_of(puzzle, config))

    def test_puzzle_texts_identify_each_drill_and_put_the_board_first(self):
        texts = self.plan["texts"]
        for key, text in texts.items():
            self.assertNotIn("://", text, key)
        for key, label in (("threat_quiz", "Threats"), ("forcing_scan", "Tactic or not?"), ("safety_check", "Safety")):
            lines = texts[key].splitlines()
            self.assertTrue(lines[0].startswith(f"Chess Coach Board → Puzzles → Solve → {label} → 10 cards."))
            self.assertEqual(lines[1], "Do the three board drills (Threats, Tactic or not?, Safety) before Chess King. "
                                       "No topic is given here, like in a real game.")
            self.assertTrue(lines[2])
        self.assertIn("No threat", texts["threat_quiz"])
        self.assertIn("Tactic or No tactic", texts["forcing_scan"])
        self.assertIn("Safe or Unsafe", texts["safety_check"])
        self.assertIn("From your games", texts["mistake_deck"])
        self.assertIn("(reviews plus up to 10 new cards)", texts["mistake_deck"])

    def test_expanded_day_routes_items_by_category(self):
        config = cd.settings(self.plan)
        rows = add_days.build_day(self.plan, {}, datetime.date(2026, 12, 3), config)
        lists = {row[3] for row in rows}
        self.assertEqual(lists, set(self.plan["lists"].values()) - {"Chess Training"})
        self.assertEqual([row[4] for row in rows], sorted(row[4] for row in rows))
        puzzles = [row for row in rows if row[3] == "Puzzles"]
        self.assertEqual([(row[1], row[4]) for row in puzzles], [("Chess Coach Board drills", 8)])

    def test_skipped_slots_preserve_the_queue_and_carried_round_for_the_next_fill(self):
        queued = {"queue": "weekday_lesson", "weekdays": [2]}
        limited_round = dict(SLOTS[5], weekdays=[2])
        self.plan["templates"]["weekday"] = [queued, limited_round, SLOTS[0]]
        config = cd.settings(self.plan)
        carried = {"name": "Chess King 10 tasks ①", "body": "carried round"}
        state = {"carry": {"ck": [carried]}}
        rows = add_days.build_day(self.plan, state, DAY, config)
        self.assertEqual([(row[1], row[4]) for row in rows], [(SLOTS[0]["name"], 2)])
        self.assertEqual(state, {"carry": {"ck": [carried]}})

        rows = add_days.build_day(self.plan, state, TODAY, config)
        self.assertEqual([(row[1], row[4]) for row in rows], [
            (self.plan["queues"]["weekday_lesson"][0]["name"], 0), (limited_round["name"], 1), (SLOTS[0]["name"], 2)])
        self.assertEqual(rows[1][2], "carried round")
        self.assertEqual(state, {"carry": {"ck": []}, "weekday_lesson": 1})

    def test_ck_slot_names_returns_three_rounds_for_each_day_template(self):
        config = cd.settings(self.plan)
        for day in self.CK_DAYS:
            with self.subTest(day=day):
                self.assertEqual(cd.ck_slot_names(self.plan, day, config), self.CK_NAMES)

    def test_build_day_places_all_three_rounds_directly_before_the_board_drills(self):
        config = cd.settings(self.plan)
        for day in self.CK_DAYS:
            with self.subTest(day=day):
                rows = add_days.build_day(self.plan, {}, day, config)
                self.assertEqual([row[1] for row in rows if row[3] == "Chess King"], self.CK_NAMES)
                titles = [row[1] for row in rows]
                quiz = titles.index("Chess Coach Board drills")
                self.assertEqual(titles[quiz - 3:quiz], self.CK_NAMES)

    def test_pausing_moves_only_the_slots_after_the_chess_king_ones(self):
        # slots.json keeps each item's template position from the day it was filled. Pausing or bringing back a
        # puzzle slot moves only the slots after the Chess King ones (the puzzles, the Sunday weekly check); games,
        # lessons and Chess King keep the positions the open items already have, so the Chess King ①/②/③ order and
        # the game order hold.
        config = cd.settings(self.plan)
        expected = {
            datetime.date(2026, 12, 3): {
                "Rapid 15+10 · game 1": 1, "Rapid 15+10 · game 2": 2,
                "Chess King 10 tasks ①": 5, "Chess King 10 tasks ②": 6, "Chess King 10 tasks ③": 7,
                "Chess Coach Board drills": 8,
            },
            datetime.date(2026, 12, 5): {
                "Rapid 15+10 · game 1": 3,
                "Chess King 10 tasks ①": 10, "Chess King 10 tasks ②": 11, "Chess King 10 tasks ③": 12,
                "Chess Coach Board drills": 13,
            },
            datetime.date(2026, 12, 6): {
                "(optional) Rapid 15+10 game": 1,
                "Chess King 10 tasks ①": 3, "Chess King 10 tasks ②": 4, "Chess King 10 tasks ③": 5,
                "Chess Coach Board drills": 6, "Weekly check": 7,
            },
        }
        for day, wanted in expected.items():
            rows = add_days.build_day(self.plan, {}, day, config)
            self.assertEqual({row[1]: row[4] for row in rows if row[1] in wanted}, wanted, day)
            self.assertEqual([row[4] for row in rows], sorted(row[4] for row in rows), day)


class SlotOrderTest(unittest.TestCase):
    # Items saved in one commit share a creationDate, so the slot index is what orders them.
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.slots = os.path.join(self.tmp, "slots.json")

    def shown(self, rows, slots):
        cd.save_json(self.slots, slots)
        lines = ["\t".join(row) for row in rows]
        with mock.patch.object(cd, "SLOTS_PATH", self.slots), mock.patch.object(cd, "run_reminders", lambda command, *names: "\n".join(lines)):
            return cd.load_items(list(LISTS.values()))

    def test_load_items_reads_the_list_column_and_the_slot_index(self):
        stamp = "2026-12-01T12:00:00.000Z"
        items = self.shown(
            [
                ["a", "2026-12-09", "0", "Chess King: Mixed defense 10 tasks", "n", stamp, "Chess King"],
                ["b", "2026-12-09", "0", "Video: made up", "n", stamp, "Videos"],
            ],
            {"a": 5},
        )
        self.assertEqual([(i["id"], i["list"], i["slot"]) for i in items], [("a", "Chess King", 5), ("b", "Videos", cd.NO_SLOT)])

    def test_legacy_weekday_keeps_stored_order_round_ranks_and_game_matches(self):
        plan = expanded_plan()
        config = cd.settings(plan)
        titles = [
            "Video: sample", "Rapid 15+10 · game 1", "Review game 1", "Rapid 15+10 · game 2", "Review game 2",
            "(optional) Rapid game 3", "(optional) Review game 3", "Lesson: sample",
            "Chess King: Mixed defense 10 tasks", "Chess King: Attack 10 tasks", "Chess King: Defense Level 3 #1~10",
            "Threat quiz ×10", "Tactic or not? ×10", "Safety check ×10", "Mistake review", "Simple Defense mate ×10",
        ]
        lists = ["Videos"] + ["Games"] * 6 + ["Study"] + ["Chess King"] * 3 + ["Puzzles"] * 5
        rows = [[str(slot), str(DAY), "0", title, "n", "2026-11-30T12:00:00.000Z", lists[slot]]
                for slot, title in enumerate(titles)]
        items = self.shown(rows[::-1], {row[0]: slot for slot, row in enumerate(rows)})
        ordered = sorted(items, key=cd.stream_order)
        self.assertEqual([(i["slot"], i["title"]) for i in ordered], list(enumerate(titles)))
        rounds = sorted((i for i in items if i["list"] == "Chess King"), key=cd.holder_order)
        self.assertEqual([(r["slot"], cd.placeholder_title(plan, rounds, index, config)) for index, r in enumerate(rounds)],
                         [(8, "Chess King 10 tasks ①"), (9, "Chess King 10 tasks ②"), (10, "Chess King 10 tasks ③")])

        start, _ = cd.game_window(DAY, config)
        games = [made_up_game(f"https://www.chess.com/game/live/9000000000{n:02d}", start + n,
                              {"username": config["user"], "rating": 700, "result": "win"},
                              {"username": f"opponent_{n}", "rating": 710, "result": "resigned"}) for n in (1, 2, 3)]
        ops = {}
        with mock.patch.object(cd, "fetch_rapid_games", return_value=games), contextlib.redirect_stdout(io.StringIO()):
            report = cd.check_games(plan, {"closed_through": "2026-11-30"}, items, ops, TODAY, config)
        self.assertEqual(report, ["games: 2026-12-01..2026-12-01 checked, 3 item(s) filled"])
        self.assertEqual(set(ops), {"1", "3", "5"})
        for key, game in zip(("1", "3", "5"), games):
            self.assertTrue(ops[key]["completed"])
            self.assertEqual(ops[key]["body"].splitlines()[-1], game["url"])

    def test_load_items_accepts_seven_fields_and_an_optional_eighth_stamp(self):
        row = ["a", "2026-12-06", "1", "Video: sample", "first\\nsecond", "2026-12-01T08:00:00.000Z", "Videos"]
        stamp = "2026-12-04T13:00:00.000Z"
        legacy, empty, stamped = self.shown([row, row + [""], row + [stamp]], {"a": 3})
        self.assertEqual(legacy["completed_at"], "")
        self.assertEqual(empty, legacy)
        self.assertEqual(stamped, dict(legacy, completed_at=stamp))

    def test_load_items_returns_the_foreign_list_and_stamp_for_the_callers_own_check(self):
        row = ["stray", "2026-12-06", "1", "Video: sample", "first\\nsecond", "2026-12-01T08:00:00Z",
               "Other list", "2026-12-04T13:00:00Z"]
        self.assertEqual(self.shown([row], {"stray": 3}), [{
            "id": "stray", "date": "2026-12-06", "day": datetime.date(2026, 12, 6), "completed": True,
            "title": "Video: sample", "notes": "first\nsecond", "created": row[5], "list": "Other list",
            "completed_at": row[7], "slot": 3,
        }])

    def test_tied_creation_dates_follow_the_week_plan_slot_not_the_title(self):
        # Week 12-07 plans mixed defense as (1) and attack as (2), but "Attack" sorts before "Mixed" by title.
        stamp = "2026-12-01T12:00:00.000Z"
        rows = [
            ["attack", "2026-12-09", "0", "Chess King: Attack 10 tasks", "n", stamp, "Chess King"],
            ["mixed", "2026-12-09", "0", "Chess King: Mixed defense 10 tasks", "n", stamp, "Chess King"],
        ]
        without = self.shown(rows, {})
        self.assertEqual([i["id"] for i in sorted(without, key=cd.stream_order)], ["attack", "mixed"])
        planned = self.shown(rows, {"mixed": 8, "attack": 9})
        self.assertEqual([i["id"] for i in sorted(planned, key=cd.stream_order)], ["mixed", "attack"])

    def test_the_order_is_day_then_slot_then_creation_date_then_title(self):
        early, late = "2026-12-01T12:00:00.000Z", "2026-12-01T12:00:05.000Z"
        rows = [
            ["unknown", "2026-12-09", "0", "Video: b", "n", early, "Videos"],
            ["slot2", "2026-12-09", "0", "Video: a", "n", late, "Videos"],
            ["slot1", "2026-12-09", "0", "Video: z", "n", late, "Videos"],
            ["next_day", "2026-12-10", "0", "Video: a", "n", early, "Videos"],
            ["tie_late", "2026-12-09", "0", "Video: c", "n", late, "Videos"],
            ["tie_early", "2026-12-09", "0", "Video: d", "n", early, "Videos"],
        ]
        items = self.shown(rows, {"slot1": 1, "slot2": 2, "tie_late": 2, "tie_early": 2, "next_day": 0})
        self.assertEqual(
            [i["id"] for i in sorted(items, key=cd.stream_order)],
            ["slot1", "tie_early", "slot2", "tie_late", "unknown", "next_day"],
        )

    def test_slots_not_seen_for_thirty_days_are_pruned(self):
        cd.save_json(self.slots, {"here": 1, "gone_new": 2, "gone_old": 3})
        state = {"slots_absent": {"gone_old": "2026-11-02", "back": "2026-11-01"}}
        present = [item("here", "x"), item("back", "y")]
        with mock.patch.object(cd, "SLOTS_PATH", self.slots):
            cd.prune_slots(state, present, TODAY)
            self.assertEqual(cd.load_json(self.slots, None), {"here": 1, "gone_new": 2})
        self.assertEqual(state["slots_absent"], {"gone_new": "2026-12-02"})


class HandChangedShiftTest(unittest.TestCase):
    # A hand-changed Chess King item stays where it is while its date is in the future; the others slide around it.
    HAND = "[Changed by hand · 12/2] swapped to attack"
    NOTHING_AHEAD = {"openings": [], "partial": 0}

    def shift(self, items, ahead=None):
        ops, additions, state = {}, [], {}
        with contextlib.redirect_stdout(io.StringIO()):
            lines = cd.shift_streams(PLAN, state, items, ops, additions, TODAY, ahead or self.NOTHING_AHEAD, CONFIG)
        return ops, additions, state, lines

    def test_positional_shift_accepts_chess_king_dates_and_returns_four_field_additions(self):
        dates = [TODAY + datetime.timedelta(days=n) for n in (1, 2)]
        items = [item("round", "Chess King: sample", dates[1] + datetime.timedelta(days=1), notes="Practice")]
        ops, additions = {}, []
        with contextlib.redirect_stdout(io.StringIO()):
            lines = cd.shift_streams(PLAN, {}, items, ops, additions, TODAY, {"openings": dates, "partial": 0}, CONFIG)
        self.assertEqual([(index, date, title, notes, target) for index, (date, title, notes, target) in enumerate(additions)], [
            (0, "2026-12-03", "Chess King: sample", "Practice", "Chess King"),
            (1, "2026-12-04", "Chess King 10 tasks ①", "c", "Chess King"),
        ])
        self.assertEqual(ops["round"], {"id": "round", "newName": "Chess King 10 tasks ①", "body": "c"})
        self.assertIn("ck-ahead: 2 done early, 0 partial, pulled 1 round(s) forward", lines)
        self.assertFalse(any(line.startswith("done-ahead:") for line in lines))

    def test_shift_streams_leaves_hand_changed_items_in_place(self):
        past = item("past", "Chess King: Mixed defense 10 tasks (30~40)", day=DAY, notes="past body", slot=0)
        pinned = item("pinned", "Chess King: Attack 10 tasks", day=datetime.date(2026, 12, 3), notes=f"set by hand\n{self.HAND}", slot=0)
        first = item("first", "Chess King: Defense Level 3 #126~135", day=datetime.date(2026, 12, 3), notes="first body", slot=1)
        second = item("second", "Chess King: Defense Level 3 #136~145", day=datetime.date(2026, 12, 4), notes="second body", slot=0)
        ops, additions, state, _ = self.shift([past, pinned, first, second])
        self.assertNotIn("pinned", ops)
        self.assertEqual(ops["first"]["newName"], "Chess King: Mixed defense 10 tasks (30~40)")
        self.assertEqual(ops["first"]["body"], "past body\n(moved from 12/1)")
        self.assertEqual((ops["second"]["newName"], ops["second"]["body"]), ("Chess King: Defense Level 3 #126~135", "first body"))
        self.assertEqual(state["carry"]["ck"], [{"name": "Chess King: Defense Level 3 #136~145", "body": "second body"}])
        self.assertEqual(ops["past"], {"id": "past", "delete": True})

    def test_a_pinned_item_keeps_its_place_in_the_placeholder_numbering(self):
        pinned = item("pinned", "Chess King: Attack 10 tasks", day=datetime.date(2026, 12, 5), notes=f"set by hand\n{self.HAND}", slot=0)
        _, additions, _, _ = self.shift([pinned], {"openings": [datetime.date(2026, 12, 5)], "partial": 0})
        self.assertEqual([(row[0], row[1]) for row in additions], [("2026-12-05", "Chess King 10 tasks ②")])

    def test_a_hand_changed_item_whose_date_is_past_is_carried_with_its_hand_line(self):
        stranded = item("stranded", "Chess King: Attack 10 tasks", day=DAY, notes=f"set by hand\n{self.HAND}", slot=0)
        slot = item("slot", "Chess King 10 tasks ①", day=datetime.date(2026, 12, 3), notes="c", slot=0)
        ops, _, _, _ = self.shift([stranded, slot])
        self.assertEqual(ops["slot"]["newName"], "Chess King: Attack 10 tasks")
        self.assertEqual(ops["slot"]["body"], f"set by hand\n{self.HAND}\n(moved from 12/1)")
        self.assertEqual(ops["stranded"], {"id": "stranded", "delete": True})

    def test_a_hand_changed_item_of_another_stream_is_not_pinned(self):
        video = item("video", "Video: set by hand", day=datetime.date(2026, 12, 3), notes=f"link\n{self.HAND}")
        past = item("pastv", "Video: not watched", day=DAY, notes="link2")
        ops, _, _, _ = self.shift([past, video])
        self.assertEqual(ops["video"]["newName"], "Video: not watched")

    def test_a_missing_plan_file_is_a_health_problem(self):
        problems = cd.health_problems([(None, "topup: no plan file in /made/up/plans")], TODAY, CONFIG)
        self.assertEqual([p["step"] for p in problems], ["Chess King top-ups"])
        self.assertIn("/made/up/plans", problems[0]["fix"])


class CourseOrderTest(unittest.TestCase):
    CANDIDATE = [f"Lesson: Candidate Moves · {n}. Part{n} (video)" for n in range(1, 6)]
    COURSE_Y = [f"Lesson: Course Y · {n}. Part{n}" for n in (1, 2)]
    PATTERNS = [f"Lesson: Patterns · next 5 challenges {mark}" for mark in "①②"]
    SATURDAY_ROWS = [
        (f"sat{slot}", f"Lesson: Essential Checkmate Patterns · next 5 challenges {mark}", datetime.date(2026, 12, 12), slot)
        for slot, mark in enumerate("①②")
    ]

    @staticmethod
    def shift(rows, today=TODAY, carry=None, changed=(), openings=None, completed=()):
        items = [dict(item(item_id, title, day, slot=slot, completed=item_id in completed), list=LISTS["study"])
                 for item_id, title, day, slot in rows]
        state, ops, additions = {"carry": {} if carry is None else carry}, {}, []
        with contextlib.redirect_stdout(io.StringIO()):
            lines = cd.shift_streams(PLAN, state, items, ops, additions, today, None, CONFIG,
                                     changed=changed, openings_by_stream=openings)
        return ops, additions, state["carry"], lines

    @classmethod
    def holder_after_later_chapter(cls):
        saturday = datetime.date(2026, 12, 5)
        return cls.shift([
            ("past", cls.PATTERNS[0], datetime.date(2026, 11, 28), 0),
            ("sat", cls.COURSE_Y[0], saturday, 0),
            ("next_sat", cls.PATTERNS[1], datetime.date(2026, 12, 12), 0),
            ("mon", cls.COURSE_Y[1], datetime.date(2026, 12, 7), 0),
        ], saturday)

    def test_december_6_moves_candidate_moves_back_before_its_later_chapters(self):
        today = datetime.date(2026, 12, 6)
        titles = [
            "Lesson: Candidate Moves · 1. Checks (video)",
            "Lesson: Candidate Moves · 2. Forcing Moves (video)",
            "Lesson: Candidate Moves · 3. Captures (video)",
            "Lesson: Candidate Moves · 4. Threats (video)",
            "Lesson: Candidate Moves · 5. Improve Your Worst Piece (video)",
            "Lesson: GM Wolff Forks · Lesson 1 ~ Lesson 7",
            "Lesson: GM Wolff Forks · Lesson 8 ~ Lesson 14",
        ]
        rows = [(str(day), title, datetime.date(2026, 12, day), 0) for day, title in enumerate(titles, start=5)]
        saturday = datetime.date(2026, 12, 12)
        rows.extend([
            ("sat1", "Lesson: Essential Checkmate Patterns · next 5 challenges ①", saturday, 0),
            ("sat2", "Lesson: Essential Checkmate Patterns · next 5 challenges ②", saturday, 1),
        ])
        ops, _, carry, lines = self.shift(rows, today)
        self.assertEqual([ops[str(day)]["newName"] for day in range(6, 12)], titles[:-1])
        self.assertEqual(ops["6"]["body"], "link\n(moved from 12/5)")
        self.assertEqual(carry["weekday_lesson"], [{"name": titles[-1], "body": "link"}])
        self.assertEqual(ops["5"], {"id": "5", "delete": True})
        self.assertNotIn("sat1", ops)
        self.assertNotIn("sat2", ops)
        self.assertEqual(lines, [
            "shift: sat_lesson -> weekday_lesson for Lesson: Candidate Moves · 1. Checks (video), before ch.2 on 12/6",
            "shift: weekday_lesson moved 1 past item(s) across 6 slot(s), 1 to carry",
        ])

    def test_chapter_keeps_its_stream_when_its_own_holder_is_early_enough(self):
        first, part_a, part_b = "Lesson: Course Z · 1. First", "Lesson: Other · Part A", "Lesson: Other · Part B"
        ops, _, carry, lines = self.shift([
            ("past", first, DAY, 0),
            ("a", part_a, TODAY, 0),
            ("b", part_b, datetime.date(2026, 12, 3), 0),
            ("sat", "Lesson: Course Z · 2. Second", datetime.date(2026, 12, 5), 0),
        ])
        self.assertEqual(ops["a"]["newName"], first)
        self.assertEqual(ops["b"]["newName"], part_a)
        self.assertEqual(carry["weekday_lesson"], [{"name": part_b, "body": "link"}])
        self.assertNotIn("sat", ops)
        self.assertEqual(lines, ["shift: weekday_lesson moved 1 past item(s) across 2 slot(s), 1 to carry"])

    def test_weekday_chapter_moves_to_saturday_when_its_own_holder_is_too_late(self):
        first, second = "Lesson: Course Y · 1. First", "Lesson: Course Y · 2. Second"
        ops, _, carry, lines = self.shift([
            ("past", first, DAY, 0),
            ("sat", second, datetime.date(2026, 12, 5), 0),
            ("mon", "Lesson: Other · Part A", datetime.date(2026, 12, 7), 0),
        ])
        self.assertEqual(ops["sat"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": second, "body": "link"}])
        self.assertNotIn("mon", ops)
        self.assertEqual(lines, [
            "shift: weekday_lesson -> sat_lesson for Lesson: Course Y · 1. First, before ch.2 on 12/5",
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_past_chapters_of_one_course_are_carried_in_chapter_order(self):
        first, second = "Lesson: Course Z · 1. First", "Lesson: Course Z · 2. Second"
        part_a, part_b = "Lesson: Other · Part A", "Lesson: Other · Part B"
        ops, _, carry, lines = self.shift([
            ("second", second, datetime.date(2026, 11, 30), 0),
            ("first", first, DAY, 0),
            ("a", part_a, TODAY, 0),
            ("b", part_b, datetime.date(2026, 12, 3), 0),
        ])
        self.assertEqual((ops["a"]["newName"], ops["a"]["body"]), (first, "link\n(moved from 12/1)"))
        self.assertEqual((ops["b"]["newName"], ops["b"]["body"]), (second, "link\n(moved from 11/30)"))
        self.assertEqual(carry["weekday_lesson"], [{"name": part_a, "body": "link"}, {"name": part_b, "body": "link"}])
        self.assertEqual(lines, ["shift: weekday_lesson moved 2 past item(s) across 2 slot(s), 2 to carry"])

    def test_same_day_chapters_follow_chapter_order_not_slot_order(self):
        sunday = datetime.date(2026, 12, 6)
        today = datetime.date(2026, 12, 7)
        chapters = [
            "Lesson: Candidate Moves · 1. Checks (video)",
            "Lesson: Candidate Moves · 2. Forcing Moves (video)",
            "Lesson: Candidate Moves · 3. The Opponent's Ideas (video)",
            "Lesson: Candidate Moves · 4. Imbalances (video)",
            "Lesson: Candidate Moves · 5. Improve Your Worst Piece (video)",
        ]
        wolff = ["Lesson: GM Wolff Forks · Lesson 1 ~ Lesson 7", "Lesson: GM Wolff Forks · Lesson 8 ~ Lesson 14"]
        rows = [("second", chapters[1], sunday, 3), ("first", chapters[0], sunday, 9)]
        rows.extend((str(day), title, datetime.date(2026, 12, day), 7)
                    for day, title in enumerate(chapters[2:] + wolff, start=7))
        ops, _, carry, lines = self.shift(rows, today)
        self.assertEqual([ops[str(day)]["newName"] for day in range(7, 12)], chapters)
        self.assertEqual(carry["weekday_lesson"], [{"name": title, "body": "link"} for title in wolff])
        self.assertEqual(ops["first"], {"id": "first", "delete": True})
        self.assertEqual(ops["second"], {"id": "second", "delete": True})
        self.assertEqual(lines, ["shift: weekday_lesson moved 2 past item(s) across 5 slot(s), 2 to carry"])

    def test_guard_reports_an_earlier_chapter_pushed_after_a_carried_later_one(self):
        second, third = "Lesson: Course Z · 2. Second", "Lesson: Course Z · 3. Third"
        part_a = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("past", third, DAY, 0),
            ("a", part_a, TODAY, 0),
            ("b", second, datetime.date(2026, 12, 3), 0),
        ])
        self.assertEqual(ops["a"]["newName"], third)
        self.assertEqual(ops["b"]["newName"], part_a)
        self.assertEqual(carry["weekday_lesson"], [{"name": second, "body": "link"}])
        self.assertEqual(lines, [
            "shift: weekday_lesson moved 1 past item(s) across 2 slot(s), 1 to carry",
            "shift: course order: Lesson: Course Z ch.2 in carry after ch.3 on 12/2",
        ])

    def test_guard_reports_a_chapter_in_carry_with_a_later_chapter_scheduled(self):
        patterns, first = "Lesson: Patterns · next 5 challenges ①", "Lesson: Course Y · 1. First"
        ops, _, carry, lines = self.shift([
            ("past", patterns, datetime.date(2026, 11, 28), 0),
            ("sat", first, datetime.date(2026, 12, 5), 0),
            ("mon", "Lesson: Course Y · 2. Second", datetime.date(2026, 12, 7), 0),
        ])
        self.assertEqual(ops["sat"]["newName"], patterns)
        self.assertEqual(carry["sat_lesson"], [{"name": first, "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: course order: Lesson: Course Y ch.1 in carry after ch.2 on 12/7",
        ])

    def test_two_chapters_moved_to_saturday_follow_the_weekday_chapters(self):
        first, second, *ahead = self.CANDIDATE
        others = [f"Lesson: Other · Part {part}" for part in "XYZ"]
        saturday = datetime.date(2026, 12, 5)
        rows = [("first", first, saturday, 0), ("second", second, saturday, 1)]
        rows.extend((str(day), title, datetime.date(2026, 12, day), 0)
                    for day, title in enumerate(ahead + others, start=6))
        ops, _, carry, lines = self.shift(rows + self.SATURDAY_ROWS, datetime.date(2026, 12, 6))
        self.assertEqual([ops[str(day)]["newName"] for day in range(6, 12)], self.CANDIDATE + others[:1])
        self.assertEqual(carry["weekday_lesson"], [{"name": title, "body": "link"} for title in others[1:]])
        self.assertNotIn("sat0", ops)
        self.assertNotIn("sat1", ops)
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2",
            f"shift: sat_lesson -> weekday_lesson for {second}, before ch.3 on 12/6",
            "shift: weekday_lesson moved 2 past item(s) across 6 slot(s), 2 to carry",
        ])

    def test_weekday_chapter_stays_when_the_saturday_one_joins_it(self):
        first, second, third, fourth = self.CANDIDATE[:4]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 4), 0),
            ("second", second, datetime.date(2026, 12, 5), 0),
            ("mon", third, datetime.date(2026, 12, 7), 0),
            ("tue", fourth, datetime.date(2026, 12, 8), 0),
            ("wed", other, datetime.date(2026, 12, 9), 0),
            *self.SATURDAY_ROWS,
        ], datetime.date(2026, 12, 6))
        self.assertEqual([ops[key]["newName"] for key in ("mon", "tue", "wed")], [first, second, third])
        self.assertEqual(carry["weekday_lesson"], [{"name": fourth, "body": "link"}, {"name": other, "body": "link"}])
        self.assertNotIn("sat0", ops)
        self.assertNotIn("sat1", ops)
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {second}, before ch.3 on 12/7",
            "shift: weekday_lesson moved 2 past item(s) across 3 slot(s), 2 to carry",
        ])

    def test_saturday_chapter_follows_a_past_later_chapter_with_no_successor(self):
        first, second = self.CANDIDATE[:2]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 5), 0),
            ("second", second, datetime.date(2026, 12, 4), 0),
            ("mon", other, datetime.date(2026, 12, 7), 0),
            ("sat", "Lesson: Sat thing", datetime.date(2026, 12, 12), 0),
        ], datetime.date(2026, 12, 6))
        self.assertEqual(ops["mon"]["newName"], first)
        self.assertEqual(carry["weekday_lesson"], [
            {"name": second, "body": "link\n(moved from 12/4)"}, {"name": other, "body": "link"},
        ])
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2",
            "shift: weekday_lesson moved 2 past item(s) across 1 slot(s), 2 to carry",
        ])

    def test_past_copy_of_a_duplicated_chapter_wins_the_tie(self):
        first, second = self.CANDIDATE[:2]
        # Chapter 2 was left on next Saturday by hand. Its past Friday copy draws chapter 1 into Monday's slot.
        ops, _, _, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 5), 0),
            ("past_second", second, datetime.date(2026, 12, 4), 0),
            ("ahead_second", second, datetime.date(2026, 12, 12), 0),
            ("mon", "Lesson: Other · Part A", datetime.date(2026, 12, 7), 0),
        ], datetime.date(2026, 12, 6))
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2",
            "shift: weekday_lesson moved 2 past item(s) across 1 slot(s), 2 to carry",
        ])
        self.assertEqual(ops["mon"]["newName"], first)
        self.assertNotIn("ahead_second", ops)

    def test_guard_skips_items_edited_during_the_close(self):
        first, second, third = self.CANDIDATE[:3]
        today = datetime.date(2026, 12, 6)
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 5), 0),
            ("edited", second, today, 0),
            ("mon", third, datetime.date(2026, 12, 7), 0),
            *self.SATURDAY_ROWS,
        ], today, changed={"edited"})
        self.assertNotIn("edited", ops)
        self.assertEqual(ops["mon"]["newName"], first)
        self.assertEqual(carry["weekday_lesson"], [{"name": third, "body": "link"}])
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.3 on 12/7",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_chapter_with_no_holder_in_its_own_stream_moves(self):
        first, second = self.COURSE_Y
        ops, _, carry, lines = self.shift([
            ("past", first, DAY, 0),
            ("sat", second, datetime.date(2026, 12, 5), 0),
        ])
        self.assertEqual(ops["sat"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": second, "body": "link"}])
        self.assertEqual(lines, [
            f"shift: weekday_lesson -> sat_lesson for {first}, before ch.2 on 12/5",
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_guard_reports_a_holder_landing_after_a_later_chapter(self):
        ops, _, carry, lines = self.holder_after_later_chapter()
        self.assertEqual(ops["sat"]["newName"], self.PATTERNS[0])
        self.assertEqual(ops["next_sat"]["newName"], self.COURSE_Y[0])
        self.assertEqual(carry["sat_lesson"], [{"name": self.PATTERNS[1], "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 2 slot(s), 1 to carry",
            "shift: course order: Lesson: Course Y ch.1 on 12/12 after ch.2 on 12/7",
        ])

    def test_done_chapters_are_ignored(self):
        first, second, third = self.CANDIDATE[:3]
        today, saturday = datetime.date(2026, 12, 6), datetime.date(2026, 12, 12)
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 5), 0),
            ("done", second, today, 0),
            ("slot9", third, saturday, 9),
            ("slot10", "Lesson: Sat thing", saturday, 10),
        ], today, completed={"done"})
        self.assertNotIn("done", ops)
        self.assertEqual([ops[key]["newName"] for key in ("slot9", "slot10")], [first, third])
        self.assertEqual(carry["sat_lesson"], [{"name": "Lesson: Sat thing", "body": "link"}])
        self.assertEqual(lines, ["shift: sat_lesson moved 1 past item(s) across 2 slot(s), 1 to carry"])

    def test_guard_sees_chapters_placed_on_new_items(self):
        first, second = self.COURSE_Y
        openings = {"weekday_lesson": [(datetime.date(2026, 12, 3), LISTS["study"])]}
        ops, additions, carry, lines = self.shift([
            ("second", second, DAY, 0),
            ("past_sat", self.PATTERNS[0], datetime.date(2026, 11, 28), 0),
            ("sat", first, datetime.date(2026, 12, 5), 0),
        ], openings=openings)
        self.assertEqual(additions, [("2026-12-03", second, "link\n(moved from 12/1)", LISTS["study"])])
        self.assertEqual(ops["sat"]["newName"], self.PATTERNS[0])
        self.assertEqual(carry["sat_lesson"], [{"name": first, "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 0 to carry",
            "done-ahead: weekday_lesson 1 re-dated, 0 pulled forward",
            "shift: course order: Lesson: Course Y ch.1 in carry after ch.2 on 12/3",
        ])

    def test_same_day_later_chapter_is_not_a_conflict(self):
        first, second = self.CANDIDATE[:2]
        saturday = datetime.date(2026, 12, 5)
        ops, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
            ("slot9", second, saturday, 9),
            ("slot10", "Lesson: Sat thing", saturday, 10),
        ])
        self.assertEqual([ops[key]["newName"] for key in ("slot9", "slot10")], [first, second])
        self.assertEqual(carry["sat_lesson"], [{"name": "Lesson: Sat thing", "body": "link"}])
        self.assertEqual(lines, ["shift: sat_lesson moved 1 past item(s) across 2 slot(s), 1 to carry"])

    def test_same_day_landing_is_not_later_than_the_next_chapter(self):
        first, second = self.COURSE_Y
        saturday = datetime.date(2026, 12, 5)
        # The API accepts openings on any day. A weekday opening on Saturday is the only way
        # to give the chapter an own-stream landing on the same day as its Saturday anchor.
        openings = {"weekday_lesson": [(saturday, LISTS["study"])]}
        ops, additions, carry, lines = self.shift([
            ("past", first, DAY, 0),
            ("sat", second, saturday, 0),
        ], openings=openings)
        self.assertEqual(additions, [("2026-12-05", first, "link\n(moved from 12/1)", LISTS["study"])])
        self.assertNotIn("sat", ops)
        self.assertEqual(carry["weekday_lesson"], [])
        self.assertEqual(lines, [
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 0 to carry",
            "done-ahead: weekday_lesson 1 re-dated, 0 pulled forward",
        ])

    def test_landing_uses_chapter_order_before_deciding(self):
        first, second, third = self.CANDIDATE[:3]
        ops, _, carry, lines = self.shift([
            ("second", second, datetime.date(2026, 11, 30), 0),
            ("first", first, DAY, 0),
            ("fri", "Lesson: Other · Part A", datetime.date(2026, 12, 4), 0),
            ("mon", "Lesson: Other · Part B", datetime.date(2026, 12, 7), 0),
            ("sat", third, datetime.date(2026, 12, 5), 0),
        ])
        self.assertEqual(ops["sat"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [
            {"name": second, "body": "link\n(moved from 11/30)"}, {"name": third, "body": "link"},
        ])
        self.assertEqual(lines, [
            f"shift: weekday_lesson -> sat_lesson for {first}, before ch.2",
            f"shift: weekday_lesson -> sat_lesson for {second}, before ch.3 on 12/5",
            "shift: sat_lesson moved 2 past item(s) across 1 slot(s), 2 to carry",
        ])

    def test_anchor_is_the_earliest_dated_later_chapter(self):
        first, second, third = self.CANDIDATE[:3]
        ops, _, carry, lines = self.shift([
            ("first", first, DAY, 0),
            ("mon", "Lesson: Other · Part A", datetime.date(2026, 12, 7), 0),
            ("wed", second, datetime.date(2026, 12, 9), 0),
            ("sat", third, datetime.date(2026, 12, 5), 0),
        ])
        self.assertEqual(ops["sat"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": third, "body": "link"}])
        self.assertNotIn("wed", ops)
        self.assertEqual(lines, [
            f"shift: weekday_lesson -> sat_lesson for {first}, before ch.3 on 12/5",
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_chapter_headed_for_its_own_carry_joins_a_later_chapter_in_another_carry(self):
        first, second = self.CANDIDATE[:2]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
            ("thu", other, datetime.date(2026, 12, 3), 0),
        ], carry={"weekday_lesson": [{"name": second, "body": "b"}]})
        self.assertEqual(ops["thu"]["newName"], first)
        self.assertEqual(carry["weekday_lesson"], [{"name": other, "body": "link"}, {"name": second, "body": "b"}])
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2 in carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_chapter_landing_in_the_horizon_stays_before_a_later_chapter_in_carry(self):
        first, second = self.CANDIDATE[:2]
        ops, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
            ("sat", "Lesson: Sat thing", datetime.date(2026, 12, 5), 0),
        ], carry={"weekday_lesson": [{"name": second, "body": "b"}]})
        self.assertEqual(ops["sat"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": "Lesson: Sat thing", "body": "link"}])
        self.assertEqual(carry["weekday_lesson"], [{"name": second, "body": "b"}])
        self.assertEqual(lines, ["shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry"])

    def test_guard_reports_reversed_chapters_in_one_carry(self):
        second, third = self.CANDIDATE[1:3]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("other", other, datetime.date(2026, 11, 30), 0),
            ("third", third, DAY, 0),
            ("wed", second, TODAY, 0),
        ])
        self.assertEqual(ops["wed"]["newName"], other)
        self.assertEqual(carry["weekday_lesson"], [
            {"name": third, "body": "link\n(moved from 12/1)"}, {"name": second, "body": "link"},
        ])
        self.assertEqual(lines, [
            "shift: weekday_lesson moved 2 past item(s) across 1 slot(s), 2 to carry",
            "shift: course order: Lesson: Candidate Moves ch.2 in carry after ch.3 in carry",
        ])

    def test_guard_reports_chapters_in_two_carries(self):
        first, second = self.CANDIDATE[:2]
        ops, _, carry, lines = self.shift([
            ("past", self.PATTERNS[0], datetime.date(2026, 11, 28), 0),
            ("sat", first, datetime.date(2026, 12, 5), 0),
        ], carry={"weekday_lesson": [{"name": second, "body": "b"}]})
        self.assertEqual(ops["sat"]["newName"], self.PATTERNS[0])
        self.assertEqual(carry["sat_lesson"], [{"name": first, "body": "link"}])
        self.assertEqual(carry["weekday_lesson"], [{"name": second, "body": "b"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: course order: Lesson: Candidate Moves ch.1 in sat_lesson carry, ch.2 in weekday_lesson carry",
        ])

    def test_earlier_landing_keeps_its_stream_when_the_later_past_chapter_stays(self):
        # Chapter 1 can land on Monday before chapter 2's Saturday slot.
        first, second = self.CANDIDATE[:2]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 4), 0),
            ("second", second, datetime.date(2026, 12, 5), 0),
            ("mon", other, datetime.date(2026, 12, 7), 0),
            *self.SATURDAY_ROWS,
        ], datetime.date(2026, 12, 6))
        self.assertEqual(ops["mon"]["newName"], first)
        self.assertEqual(ops["sat0"]["newName"], second)
        self.assertEqual(ops["sat1"]["newName"], self.SATURDAY_ROWS[0][1])
        self.assertEqual(carry["sat_lesson"], [{"name": self.SATURDAY_ROWS[1][1], "body": "link"}])
        self.assertEqual(carry["weekday_lesson"], [{"name": other, "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 2 slot(s), 1 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_saturday_item_before_the_later_chapter_does_not_drag_the_earlier_one(self):
        # An unrelated lesson takes Saturday's first slot, leaving the second for chapter 2.
        first, second = self.CANDIDATE[:2]
        saturday = datetime.date(2026, 12, 5)
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 4), 0),
            ("sat_thing", "Lesson: Sat thing", saturday, 0),
            ("second", second, saturday, 1),
            ("mon", other, datetime.date(2026, 12, 7), 0),
            *self.SATURDAY_ROWS,
        ], datetime.date(2026, 12, 6))
        self.assertEqual(ops["sat0"]["newName"], "Lesson: Sat thing")
        self.assertEqual(ops["sat1"]["newName"], second)
        self.assertEqual(ops["mon"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": row[1], "body": "link"} for row in self.SATURDAY_ROWS])
        self.assertEqual(carry["weekday_lesson"], [{"name": other, "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 2 past item(s) across 2 slot(s), 2 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_earlier_chapter_on_a_slot_stays_when_the_later_one_heads_for_carry(self):
        # Only chapter 1 has a slot, so chapter 2 waits in weekday carry.
        first, second = self.CANDIDATE[:2]
        ops, _, carry, lines = self.shift([
            ("second", second, datetime.date(2026, 12, 4), 0),
            ("first", first, datetime.date(2026, 12, 5), 0),
            self.SATURDAY_ROWS[0],
        ], datetime.date(2026, 12, 6))
        self.assertEqual(ops["sat0"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [{"name": self.SATURDAY_ROWS[0][1], "body": "link"}])
        self.assertEqual(carry["weekday_lesson"], [{"name": second, "body": "link\n(moved from 12/4)"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 0 slot(s), 1 to carry",
        ])

    def test_chain_of_past_chapters_keeps_streams_that_are_already_in_order(self):
        # Chapters 1 and 2 fit on Saturday, followed by chapter 3 on Sunday.
        first, second, third, fourth = self.CANDIDATE[:4]
        saturday = datetime.date(2026, 12, 5)
        ops, _, carry, lines = self.shift([
            ("third", third, datetime.date(2026, 12, 4), 0),
            ("first", first, saturday, 0),
            ("second", second, saturday, 1),
            *self.SATURDAY_ROWS,
            ("sun", fourth, datetime.date(2026, 12, 13), 0),
        ], datetime.date(2026, 12, 6))
        self.assertEqual([ops[key]["newName"] for key in ("sat0", "sat1", "sun")], [first, second, third])
        self.assertEqual(carry["sat_lesson"], [{"name": row[1], "body": "link"} for row in self.SATURDAY_ROWS])
        self.assertEqual(carry["weekday_lesson"], [{"name": fourth, "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 2 past item(s) across 2 slot(s), 2 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_chapter_heading_for_carry_follows_a_later_past_chapter_on_a_slot(self):
        # Without a weekday slot, chapter 1 needs chapter 2's Saturday slot.
        first, second = self.CANDIDATE[:2]
        ops, _, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 4), 0),
            ("second", second, datetime.date(2026, 12, 5), 0),
            self.SATURDAY_ROWS[0],
        ], datetime.date(2026, 12, 6))
        self.assertEqual(ops["sat0"]["newName"], first)
        self.assertEqual(carry["sat_lesson"], [
            {"name": second, "body": "link\n(moved from 12/5)"},
            {"name": self.SATURDAY_ROWS[0][1], "body": "link"},
        ])
        self.assertEqual(lines, [
            f"shift: weekday_lesson -> sat_lesson for {first}, before ch.2",
            "shift: sat_lesson moved 2 past item(s) across 1 slot(s), 2 to carry",
        ])

    def test_equal_landings_keep_the_earlier_chapter_in_its_stream(self):
        # The API accepts openings on any day. Only an explicit opening can make both streams land on the same day.
        first, second = self.CANDIDATE[:2]
        openings = {"weekday_lesson": [(datetime.date(2026, 12, 12), LISTS["study"])]}
        ops, additions, carry, lines = self.shift([
            ("first", first, datetime.date(2026, 12, 4), 0),
            ("second", second, datetime.date(2026, 12, 5), 0),
            self.SATURDAY_ROWS[0],
        ], datetime.date(2026, 12, 6), openings=openings)
        self.assertEqual(additions, [("2026-12-12", first, "link\n(moved from 12/4)", LISTS["study"])])
        self.assertEqual(ops["sat0"]["newName"], second)
        self.assertEqual(carry["sat_lesson"], [{"name": self.SATURDAY_ROWS[0][1], "body": "link"}])
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 0 to carry",
            "done-ahead: weekday_lesson 1 re-dated, 0 pulled forward",
        ])

    def test_dated_later_chapter_anchors_before_a_carried_one(self):
        # Chapter 3's Thursday date takes precedence over chapter 2 in carry.
        first, second, third = self.CANDIDATE[:3]
        ops, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
            ("sat", "Lesson: Sat thing", datetime.date(2026, 12, 5), 0),
            ("thu", third, datetime.date(2026, 12, 3), 0),
        ], carry={"weekday_lesson": [{"name": second, "body": "b"}]})
        self.assertEqual(ops["thu"]["newName"], first)
        self.assertEqual(carry["weekday_lesson"], [{"name": third, "body": "link"}, {"name": second, "body": "b"}])
        self.assertNotIn("sat", ops)
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.3 on 12/3",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_move_into_a_stream_with_no_items(self):
        # The carried chapter draws chapter 1 into a weekday stream with no dated items.
        first, second = self.CANDIDATE[:2]
        _, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
        ], carry={"weekday_lesson": [{"name": second, "body": "b"}]})
        self.assertEqual(carry["weekday_lesson"], [
            {"name": first, "body": "link\n(moved from 11/28)"}, {"name": second, "body": "b"},
        ])
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2 in carry",
            "shift: weekday_lesson moved 1 past item(s) across 0 slot(s), 1 to carry",
        ])

    def test_guard_reports_one_line_per_chapter(self):
        # Chapter 1 in carry conflicts with both a dated chapter and a chapter in weekday carry.
        first, second, third = self.CANDIDATE[:3]
        _, _, _, lines = self.shift([
            ("past", self.PATTERNS[0], datetime.date(2026, 11, 28), 0),
            ("sat", first, datetime.date(2026, 12, 5), 0),
            ("thu", second, datetime.date(2026, 12, 3), 0),
        ], carry={"weekday_lesson": [{"name": third, "body": "b"}]})
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: course order: Lesson: Candidate Moves ch.1 in carry after ch.2 on 12/3",
        ])

    def test_split_carry_entry_anchors_the_decision(self):
        # Chapters 2 and 3 share a carry entry and draw chapter 1 into the Thursday slot.
        first, second, third = self.CANDIDATE[:3]
        other = "Lesson: Other · Part A"
        ops, _, carry, lines = self.shift([
            ("past", first, datetime.date(2026, 11, 28), 0),
            ("thu", other, datetime.date(2026, 12, 3), 0),
        ], carry={"weekday_lesson": [{"items": [{"name": second, "body": "b"}, {"name": third, "body": "b"}]}]})
        self.assertEqual(ops["thu"]["newName"], first)
        self.assertEqual(carry["weekday_lesson"], [
            {"name": other, "body": "link"},
            {"items": [{"name": second, "body": "b"}, {"name": third, "body": "b"}]},
        ])
        self.assertEqual(lines, [
            f"shift: sat_lesson -> weekday_lesson for {first}, before ch.2 in carry",
            "shift: weekday_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
        ])

    def test_guard_sees_a_split_carry_entry(self):
        # Chapter 1 goes to Saturday carry while chapter 2 is inside a split weekday carry entry.
        first, second = self.CANDIDATE[:2]
        _, _, _, lines = self.shift([
            ("past", self.PATTERNS[0], datetime.date(2026, 11, 28), 0),
            ("sat", first, datetime.date(2026, 12, 5), 0),
        ], carry={"weekday_lesson": [{"items": [{"name": second, "body": "b"}]}]})
        self.assertEqual(lines, [
            "shift: sat_lesson moved 1 past item(s) across 1 slot(s), 1 to carry",
            "shift: course order: Lesson: Candidate Moves ch.1 in sat_lesson carry, ch.2 in weekday_lesson carry",
        ])

    def test_course_chapter_reads_real_titles(self):
        cases = [
            ("Lesson: Candidate Moves · 1. Checks (video)", ("Lesson: Candidate Moves", 1)),
            ("Course: Endgame Bootcamp · 3. Philidor's Position (4 lines)", ("Course: Endgame Bootcamp", 3)),
            ("Lesson: Do or Die with Rook Endings · 7. The Knight Pawn Exception, Part 2 ~ 8. Lucena",
             ("Lesson: Do or Die with Rook Endings", 7)),
            ("Lesson: GM Wolff Forks · Lesson 1 ~ Lesson 7 (7 challenges)", None),
            ("Lesson: Essential Checkmate Patterns · next 5 challenges ①", None),
            ("(optional) Lesson: Essential Checkmate Patterns · next 5 challenges", None),
            ("Tactics book pp. 22–36 · Ch.1 §3-3–3-4", None),
            ("Chess King: Defense Level 3 #146~155", None),
            ("Video: Pawn Endings Lessons1", None),
            ("Lesson: Endgame Drills · 1.5x speed review", None),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(cd.course_chapter(title), expected)


class ReplayTest(unittest.TestCase):
    def test_board_attempts_count_toward_the_training_day_that_starts_at_three(self):
        day = lambda stamp: cd.attempt_day(stamp, CONFIG)
        self.assertEqual(day("2026-12-01T16:00:00.000Z"), datetime.date(2026, 12, 1))
        self.assertEqual(day("2026-12-01T17:59:59.999Z"), datetime.date(2026, 12, 1))
        self.assertEqual(day("2026-12-01T18:00:00.000Z"), datetime.date(2026, 12, 2))
        self.assertIsNone(day(None))
        self.assertEqual(cd.training_day(datetime.datetime(2026, 12, 2, 2, 30, tzinfo=ZONE), CONFIG), datetime.date(2026, 12, 1))

    def test_a_time_without_an_offset_is_read_on_the_plan_clock(self):
        # The board writes legacy deck answers as local wall times with no offset; they are read in the plan's
        # timezone, whatever this machine's timezone is.
        utc = cd.settings(dict(PLAN, timezone="UTC"))
        self.assertEqual(cd.attempt_day("2026-12-01T05:00:00", utc), datetime.date(2026, 12, 1))
        self.assertEqual(cd.attempt_day("2026-12-01T02:59:59", utc), datetime.date(2026, 11, 30))
        self.assertEqual(cd.attempt_day("2026-12-01T03:00:00", CONFIG), datetime.date(2026, 12, 1))

    def test_local_day_boundaries(self):
        self.assertEqual(cd.local_day("2026-11-30T15:00:00.000Z", ZONE), datetime.date(2026, 12, 1))
        self.assertEqual(cd.local_day("2026-11-30T14:59:59.999Z", ZONE), datetime.date(2026, 11, 30))
        self.assertIsNone(cd.local_day(None, ZONE))


if __name__ == "__main__":
    unittest.main()
