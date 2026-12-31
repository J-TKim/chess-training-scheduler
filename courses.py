COURSES = {
    24: dict(
        kind="themes", side="attack", name="Elementary Chess Tactics 1", chapters=(1, 51, 69, 80, 90, 109),
        themes={
            69: dict(number=3, name="Double check", short="double check", range=(20, 70), default=(30, 40)),
            80: dict(number=4, name="Discovered check", short="discovered check", range=(10, 40), default=(30, 40)),
            90: dict(number=5, name="Removing the king's defenders", short="king defenders", range=(40, 110), default=(60, 80)),
            109: dict(number=6, name="Removing the back-rank defenders", short="back-rank defenders", range=(30, 100), default=(60, 80)),
        },
    ),
    98: dict(
        kind="topics", side="defense", turn=1, name="Art of Defense", family="mixed", climb=True, skip=(59,),
        level_name="Defending From Mate", levels={1: (52, 49), 2: (53, 131), 3: (57, 168), 4: (58, 122)},
        content="retreat, defend with another piece, take the attacker, interpose", capture="Taking an attacking piece",
        topics={
            41: dict(name="Interception", tip="Look for a piece of yours that can step onto the attacking line."),
            15: dict(name="Defending with another piece",
                     tip="Look for a piece of yours that can step onto a square guarding the attacked piece."),
        },
        range=(10, 110), default=(30, 40), floor=30, cap=(30, 40), min_new=10, low_pool=20,
    ),
    42: dict(kind="mate", lessons=(85, 86, 87, 88, 89, 90, 91)),
    163: dict(
        kind="mate", side="mate", turn=1, name="Level 4 - Intermediate: 1000 to 1200 ELO", chapter="Defending against mate in 1",
        parts={2: ("Part 1", 23), 3: ("Part 2", 100)}, filter="ELO 1000 to 1200, category Basic training",
    ),
    104: dict(
        kind="mate", side="mate", turn=2, name="Defense and counter attack", chapter="Avoiding checkmate",
        parts={3: ("Volume 1", 100), 4: ("Volume 2", 100), 5: ("Volume 3", 100), 6: ("Volume 4", 100), 7: ("Volume 5", 61)},
        filter="ELO 1400 to 1600, category Tactics",
    ),
    9: dict(
        kind="mate", side="mate", turn=3, name="Advanced Defense (Chess Puzzles)", chapter="Avoiding checkmate",
        parts={3: ("Volume 1", 88), 4: ("Volume 2", 99), 5: ("Volume 3", 92), 6: ("Volume 4", 35)},
        filter="ELO 1600 to 1800, category Tactics",
    ),
    26: dict(
        kind="band", side="attack", turn=1, name="Elementary Chess Tactics 2", short="ECT 2", key="ect",
        field="allAttack", tag="ck-attack", family="attack_all", rounds="rounds",
        strict=False, always=True, warn=True, range=(20, 160), default=(50, 70), floor=80,
        chapters={
            1: ('Annihilation of defense of a piece', (2, 3, 4, 5, 6, 7, 8, 10, 11, 13, 14, 15, 16, 17)),
            18: ('Annihilation of an important square defense', (19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29)),
            30: ('Decoy of a king to a mating net', (31, 32, 33, 34, 35, 36, 37)),
            39: ('Decoy to a knight fork', (40, 41, 42, 43, 44, 45, 46, 47, 48, 49)),
            50: ('Distracting a piece defending other piece', (51, 52, 53, 55, 56, 58, 59, 60, 62, 63, 65, 66, 67, 68)),
            69: ('Intercepting a piece defending other piece', (70, 71, 72, 73, 74, 75, 76, 77)),
        },
        tasks=1810,
    ),
    99: dict(
        kind="open", side="attack", turn=3, name="Beginner Tactics Themes 1", short="BTT 1", key="btt",
        family="attack_btt1", always=True,
        chapters={
            2: ('Clearing diagonals', (3, 4, 5, 6)),
            7: ('Clearing important squares', (8, 9, 10, 11)),
            12: ('Clearing files', (13, 14)),
            15: ('Clearing ranks', (15,)),
            16: ('Decoying to Queen forks', (17, 18, 19, 20)),
            21: ('Decoying to attack lines', (22, 23, 24, 25)),
            26: ('Decoying to pins', (26,)),
            27: ('Opening ranks', (27,)),
            28: ('Opening diagonals', (28,)),
            29: ('Opening the d and e-files', (29,)),
            30: ('Opening the c and f-files', (30,)),
            31: ('Opening the g-file', (31,)),
            32: ('Opening the h-file', (33, 34)),
        },
        tasks=2399,
    ),
    8: dict(
        kind="chapters", side="attack", turn=2, name="Chess Tactics for Beginners", key="ctb",
        switch="course_8_after_ect_2", draws=(15, 22, 27),
        root=1,
        chapters={
            2: ('Mate in 1', (3, 4, 5, 6, 7, 8)),
            9: ('Winning material', (10, 11, 12, 13)),
            14: ('Draw', (14,)),
            15: ('Mate in 2', (16, 17, 18, 19, 20, 21)),
            22: ('Sacrifice material', (23, 24, 25, 26)),
            27: ('How to proceed?', (27,)),
        },
        tasks=1268,
    ),
    162: dict(
        kind="band", side="defense", turn=2, name="Level 3 - Club Player: 600 to 1000 ELO", short="Protecting pieces", key="protect",
        filter="ELO 600 to 1000, category Basic training",
        only=True, strict=False, range=(10, 50), default=(40, 50), floor=30,
        chapters={
            1: ("Protecting your pieces", (2, 3, 4, 5)),
        },
        tasks=274,
    ),
}


def courses():
    rows = {}
    for course, entry in COURSES.items():
        row = dict(course=course, **entry)
        rows[course] = row
        kind = row["kind"]
        row["pool"] = row["key"] if kind == "chapters" else row.get("side")
        if "parts" in row:
            row["pool"] = None
            row["parts"] = row["parts"].copy()
            row["lessons"] = tuple(row["parts"])
        if kind in ("themes", "topics"):
            row["scan"] = row["pool"] + "Pool" if kind == "themes" else "pool"
            row[kind] = {chapter: info.copy() for chapter, info in row[kind].items()}
        if "levels" in row:
            row["levels"] = row["levels"].copy()
        if "key" in row:
            key = row["key"]
            row.setdefault("strict", True)
            row.setdefault("always", False)
            row.setdefault("warn", False)
            row.setdefault("field", key)
            row.setdefault("tag", "ck-" + key)
            row.setdefault("family", row["side"] + "_" + key)
            row.setdefault("rounds", key + "_rounds")
            if kind == "band":
                row["scan"] = row["field"] + "Pool"
            elif kind == "open":
                row["seeded"] = key + "_seeded"
                row["attempted"] = key + "_attempted"
            elif kind == "chapters":
                row["counts"] = key + "_pool"
                row["chapter"] = key + "_chapter"
            row["chapters"] = row["chapters"].copy()
            row["lessons"] = tuple(lesson for _, lessons in row["chapters"].values() for lesson in lessons)
    return rows


def separate():
    return [row for row in courses().values() if row["kind"] in ("band", "open", "chapters")]


def only(kind):
    return next(row for row in courses().values() if row["kind"] == kind)


def turns(side, config):
    return sorted((row for row in courses().values()
                   if row.get("side") == side and "turn" in row and ("switch" not in row or config.get(row["switch"]))),
                  key=lambda row: row["turn"])
