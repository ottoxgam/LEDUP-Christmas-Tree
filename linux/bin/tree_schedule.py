#!/usr/bin/env python3
"""tree_schedule: the small runner for the tree's daily ON and OFF.

    python3 tree_schedule.py tick       run this every minute (cron or a systemd timer)
    python3 tree_schedule.py show       print the schedule the app saved

Reads state/schedule.json (written by the web app, git-ignored). Sends only when the schedule is enabled and an ON or OFF time has
just passed (within 30 minutes, once a day); every send goes through tree.py, so the kill switch and the lock apply.
Python 3.9, standard library only.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tree_core  # noqa: E402


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["tick"]:
        tree_core.tick(log=lambda m: print("tree-schedule: " + m, flush=True))
        return 0
    if argv == ["show"]:
        s = tree_core.load_schedule()
        print(json.dumps(s, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
