"""A stand-in Claude Code hook that allows everything and writes down what it was asked.

Usage: hook.py FILE. Each payload becomes one line of FILE.
"""

import json
import sys

payload = json.load(sys.stdin)
with open(sys.argv[1], "a", encoding="utf-8") as record:
    record.write(json.dumps(payload) + "\n")
