# Stand-in for the board's `python -m server.insights explain --batch` in test_close_day.py, so tests never start uv.
# Usage: python explain_stub.py ok|fail|slow < batch.json
#   ok   answers every item; an item whose fen is "bad" gets an "error" key, like the real CLI; with a "player", each
#        move's text starts with "You: " or "They: ", counted from the side to move in the FEN, like the real CLI
#   fail exits 2 with an error on stderr
#   slow sleeps longer than the tests' timeout
import json
import sys
import time

mode = sys.argv[1]
items = json.load(sys.stdin)
if mode == "fail":
    print("error: stdin is not JSON: made-up failure", file=sys.stderr)
    sys.exit(2)
if mode == "slow":
    time.sleep(10)
answers = []
for item in items:
    if item["fen"] == "bad":
        answers.append({"id": item["id"], "fen": item["fen"], "error": "bad FEN 'bad'"})
        continue
    player = item.get("player")
    mover = "white" if item["fen"].split()[1] == "w" else "black"
    moves = []
    for san in item["moves"]:
        label = "" if player is None else "You: " if player == mover else "They: "
        moves.append({"san": san, "text": f"{label}explains {san}"})
        mover = "black" if mover == "white" else "white"
    answers.append({"id": item["id"], "fen": item["fen"], "moves": moves})
print(json.dumps(answers, ensure_ascii=False))
