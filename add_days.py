import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import zoneinfo

BASE = os.path.abspath(os.path.expanduser(os.environ.get("CHESS_SCHEDULER_DIR") or os.path.dirname(__file__)))
PLAN_PATH = os.path.join(BASE, "plan.json")
STATE_PATH = os.path.join(BASE, "state.json")
SLOTS_PATH = os.path.join(BASE, "slots.json")
LOG_PATH = os.path.join(BASE, "run.log")
TEMPLATE_BY_WEEKDAY = {5: "saturday", 6: "sunday"}
CK_CARRY = "ck"
MATE_DEFENSE_TEXT = "@ck_mate_defense"
COUNT = r"\d+"
STREAM_MARKERS = (("video", "commute_video"), ("course", "sat_course"), ("book", "sat_book"), ("sun_lesson", "sun_lesson"))
POOL_MARKERS = (("ck_attack", "attack"), ("ck_mixed", "defense"))


def marker_forms(value):
    return list(value) if isinstance(value, list) else [value]


def template_pattern(form, **groups):
    pattern = re.escape(form)
    for name, group in groups.items():
        pattern = pattern.replace(re.escape("{" + name + "}"), f"(?P<{name}>{group})")
    return re.compile(pattern)


def slot_names(slot):
    return [slot["name"]] + slot.get("aliases", [])


def settings(plan):
    forms = {key: marker_forms(value) for key, value in plan["markers"].items() if isinstance(value, (str, list))}
    tasks = forms["ck_tasks"]
    return {
        "timezone": zoneinfo.ZoneInfo(plan["timezone"]),
        "day_start": plan["day_start_hour"],
        "done_ahead_streams": tuple(plan.get("done_ahead_streams", ())),
        "partial_min_share": plan.get("partial_min_share", 0),
        **{key: value for key, value in plan.items() if key.startswith("course_")},
        "user": os.environ.get("CHESSCOM_USERNAME", "").strip() or plan["chess_com_user"],
        "checkpoints": tuple(tuple(pair) for pair in plan["clock_checkpoints"]),
        "time_control": plan["clock_time_control"],
        "mate_titles": {
            name
            for template in (*plan["templates"].values(), plan.get("paused_slots", []))
            for slot in template if slot.get("body") == MATE_DEFENSE_TEXT
            for name in slot_names(slot)
        },
        "forms": forms,
        "write": {key: values[0] for key, values in forms.items()},
        "streams": tuple(
            (tuple(forms.get(key, []) if key == "sun_lesson" else forms[key]), stream)
            for key, stream in STREAM_MARKERS
        ),
        "pools": tuple((tuple(forms[key]), pool) for key, pool in POOL_MARKERS),
        "tasks": [template_pattern(form, n=COUNT) for form in tasks],
        "placeholder": [template_pattern(f"{king} {form}", n=COUNT) for king in forms["chess_king"] for form in tasks],
        "left": [template_pattern(form, n=COUNT) for form in forms["ck_left"]],
        "range": [re.compile(re.escape(form) + r" (\d+) .*?#(\d+)(?:~(\d+))?") for form in forms["ck_range"]],
        "why": [template_pattern(f"[{form}]", day=r"\d+/\d+", index=COUNT, total=COUNT) for form in forms["why"]],
        "topup_why": [template_pattern(f"[{form}]", day=r"\d+/\d+", n=COUNT) for form in forms["topup_why"]],
        "average": [re.compile(re.escape(form) + r" (\d+(?:\.\d+)?)") for form in forms["average_score"]],
        "chapter": [re.compile(re.escape(form) + r" (\d)(?:\s*[~–-]\s*(\d))?") for form in forms["chapter"]],
        "difficulty": [re.compile(re.escape(form) + r" (\d+)\s*[~–-]\s*(\d+)") for form in forms["difficulty"]],
        "blocks": tuple(f"[{form} ·" for form in forms["result"]),
        "progress_blocks": tuple(f"[{form} ·" for key in ("progress", "ahead") for form in forms[key]),
        "overrides": tuple(f"[{form} · " for form in forms["override"]),
        "paused": tuple(f"[{form} · " for form in forms.get("paused", [])),
    }


def is_placeholder(name, config):
    return any(pattern.match(name) for pattern in config["placeholder"])


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def log(message):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {message}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_reminders(command, *args, stdin=None):
    result = subprocess.run(
        [os.path.join(BASE, "reminders"), command, *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{command} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def chess_lists(plan):
    lists = list(plan["lists"].values())
    protected = sorted(set(lists) & set(plan.get("protected_lists", [])))
    if protected:
        raise RuntimeError(f"refusing to touch the protected list(s) {', '.join(protected)}")
    return lists


def existing_dates(lists):
    output = run_reminders("dates", *lists)
    return {line.strip() for line in output.splitlines() if line.strip()}


def expand(text, texts):
    if text.startswith("@"):
        return texts[text[1:]]
    return text


def take_carry(state, key):
    carried = state.get("carry", {}).get(key, [])
    return carried.pop(0) if carried else None


def next_ck_round(state, slot, config):
    carried = take_carry(state, CK_CARRY)
    if not carried:
        return slot
    if is_placeholder(carried["name"], config):
        return {"name": slot["name"], "body": carried["body"]}
    return carried


def next_from_queue(plan, state, queue_name):
    carried = take_carry(state, queue_name)
    if carried:
        return carried
    queue = plan["queues"].get(queue_name, [])
    index = state.get(queue_name, 0)
    if index < len(queue):
        state[queue_name] = index + 1
        return queue[index]
    return plan["fallback"][queue_name]


def fills_on(slot, day):
    return "weekdays" not in slot or day.weekday() in slot["weekdays"]


def build_day(plan, state, day, config):
    template = plan["templates"][TEMPLATE_BY_WEEKDAY.get(day.weekday(), "weekday")]
    items = []
    for index, slot in enumerate(template):
        if not fills_on(slot, day):
            continue
        if "queue" in slot:
            entry = next_from_queue(plan, state, slot["queue"])
        elif is_placeholder(slot["name"], config):
            entry = next_ck_round(state, slot, config)
        else:
            entry = slot
        list_name = plan["lists"][slot.get("category", "general")]
        for part in entry.get("items", [entry]):
            items.append((day.isoformat(), part["name"], expand(part["body"], plan["texts"]), list_name, index))
    return items


def to_row(item):
    date, name, body, list_name = item[:4]
    clean = lambda s: s.replace("\t", " ").replace("\r", "")
    return "\t".join([date, clean(name), clean(body).replace("\n", "\\n"), list_name])


def horizon(plan, today):
    return [today + datetime.timedelta(days=i) for i in range(1, plan["horizon_days"] + 1)]


def missing_days(targets, present):
    return [d for d in targets if d.isoformat() not in present]


def add_items(plan, items):
    lists = chess_lists(plan)
    for item in items:
        if item[3] not in lists:
            raise ValueError(f"list outside the plan: {item[3]!r}")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".tsv", delete=False) as f:
        f.write("\n".join(to_row(i) for i in items) + "\n")
        rows_path = f.name
    try:
        created = run_reminders("add", plan["lists"]["general"], rows_path).splitlines()
    finally:
        os.unlink(rows_path)
    if len(created) != len(items):
        raise RuntimeError(f"add created {len(created)} of {len(items)} items")
    new_slots = {line.split("\t")[0]: item[4] for line, item in zip(created, items) if len(item) > 4}
    if new_slots:
        slots = load_json(SLOTS_PATH, {})
        slots.update(new_slots)
        save_json(SLOTS_PATH, slots)
    return len(created)


def main():
    dry_run = "--dry-run" in sys.argv
    plan = load_json(PLAN_PATH, None)
    state = load_json(STATE_PATH, {})
    targets = horizon(plan, datetime.date.today())
    missing = missing_days(targets, existing_dates(chess_lists(plan)))
    if not missing:
        log(f"ok: {targets[0]}..{targets[-1]} already present, nothing added")
        return
    config = settings(plan)
    items = [item for day in missing for item in build_day(plan, state, day, config)]
    if dry_run:
        for item in items:
            print(" | ".join(item[:4]))
        return
    created = add_items(plan, items)
    save_json(STATE_PATH, state)
    log(f"added {created} items for {', '.join(d.isoformat() for d in missing)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"error: {exc}")
        sys.exit(1)
