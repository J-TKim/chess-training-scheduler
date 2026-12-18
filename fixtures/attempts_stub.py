# Stand-in for `python -m server.insights attempts --mode <m>` in test_close_day.py, so tests never start uv.
# Usage: python attempts_stub.py ok|fail|garbage|other|slow --mode <m>
#   ok      prints {"mode", "docs", "records"} for scan; any other quiz fails the way the board's argparse does
#   fail    exits 1 with a traceback on stderr
#   garbage prints text that is not JSON
#   other   answers for scan whatever quiz was asked
#   slow    sleeps longer than the tests' timeout
import json
import sys
import time

behaviour, mode = sys.argv[1], sys.argv[3]
if behaviour == "slow":
    time.sleep(10)
if behaviour == "fail":
    print("Traceback (most recent call last):\nRuntimeError: made-up failure", file=sys.stderr)
    sys.exit(1)
if behaviour == "garbage":
    print("not json")
    sys.exit(0)
if behaviour == "ok" and mode != "scan":
    print("usage: python -m server.insights attempts [-h] [--mode {scan}]", file=sys.stderr)
    print(f"python -m server.insights attempts: error: argument --mode: invalid choice: '{mode}' (choose from scan)", file=sys.stderr)
    sys.exit(2)
print(json.dumps({"mode": "scan", "docs": {"scn-1": {"pid": "scn-1", "history": []}}, "records": {"scn-1": {"id": "scn-1"}}}))
