import csv
import json
import os
import tempfile
import time

import zmq

ADDRESS = "tcp://localhost:3252"

context = zmq.Context()
socket = None


def connect():
    global socket
    if socket is not None:
        socket.close(linger=0)
    socket = context.socket(zmq.REQ)
    socket.connect(ADDRESS)


def ask_raw(text):
    """Send text as given. Return the parsed reply, or None if nothing came back in 3 seconds."""
    socket.send_string(text)
    if socket.poll(3000) == 0:
        connect()
        return None
    return json.loads(socket.recv_string())


def ask(request):
    return ask_raw(json.dumps(request))


def write_csv(rows):
    """Write rows to a temporary CSV file and return its full path."""
    handle, path = tempfile.mkstemp(suffix=".csv")
    with os.fdopen(handle, "w", newline="", encoding="utf-8") as file:
        csv.writer(file).writerows(rows)
    return path


failures = 0


def check(name, passed):
    global failures
    failures += not passed
    print(("PASS: " if passed else "FAIL: ") + name)


connect()
three_rows = write_csv([["title", "type"], ["Dune", "book"], ["Hades", "game"], ["Abbey Road", "album"]])

# ??? : the card's first criterion. What request, and what must the reply hold?
reply = ask({"action": "import_file", "path": three_rows})
check("three data rows give three items",
      reply is not None and reply["status"] == "ok" and len(reply["items"]) == 3)

# ??? : a bad request, then a good one right after
ask({"action": "banana"})
ask_raw("this is not json")
reply = ask({"action": "import_file", "path": three_rows})
check("good request right after errors", reply is not None and reply["status"] == "ok")

# Responsiveness: 100 requests in a row, each under 100 ms
slowest = 0
all_ok = True
for _ in range(100):
    start = time.perf_counter()
    reply = ask({"action": "import_file", "path": three_rows})
    slowest = max(slowest, time.perf_counter() - start)
    all_ok = all_ok and reply is not None and reply["status"] == "ok" and len(reply["items"]) == 3
check("100 requests all correct", all_ok)
check(f"slowest reply {slowest * 1000:.1f} ms (limit 100 ms)", slowest < 0.1)

# The service must never change the file it reads
before = open(three_rows, "rb").read()
ask({"action": "import_file", "path": three_rows})
check("source file is unchanged", open(three_rows, "rb").read() == before)

print(f"\n{failures} failures")