# Data Importer microservice.
# It waits for one request at a time on port 3252 (ZeroMQ), reads a CSV file,
# and sends back the rows as dictionaries. It never writes or changes any file.

import csv
import json

import zmq

PORT = 3252

BAD_REQUEST = "BAD_REQUEST"
MISSING_FIELD = "MISSING_FIELD"
FILE_NOT_FOUND = "FILE_NOT_FOUND"
UNREADABLE_FILE = "UNREADABLE_FILE"
EMPTY_FILE = "EMPTY_FILE"
MISSING_COLUMN = "MISSING_COLUMN"
DUPLICATE_COLUMN = "DUPLICATE_COLUMN"


def ok_reply(columns_used, ignored_columns, items, skipped):
    """Build the reply used when the import worked."""
    return {"status": "ok", "columns_used": columns_used,
            "ignored_columns": ignored_columns, "items": items, "skipped": skipped}


def error_reply(code, message):
    """Build the reply used whenever something is wrong."""
    return {"status": "error", "code": code, "message": message}


def clean(text):
    """Return text without stray spaces and in lower case, for comparing names."""
    return text.strip().lower()


def shorten(text, limit=300):  # pragma: no cover
    """Cut long text so it fits on the screen."""
    return text if len(text) <= limit else text[:limit] + " ..."


def is_text_list(value):
    """Return True if value is a list that holds only text."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def find_problem(request):
    """Return an error reply if the request is unusable, or None if it is fine."""
    if not isinstance(request, dict):
        return error_reply(BAD_REQUEST, "Request must be a JSON object")
    
    if request.get("action") != "import_file":
        return error_reply(BAD_REQUEST, "Unknown action: " + str(request.get("action")))
    
    path = request.get("path")
    if not isinstance(path, str) or path == "":
        return error_reply(MISSING_FIELD, "Missing required field: path")
    
    if "has_header" in request and not isinstance(request["has_header"], bool):
        return error_reply(BAD_REQUEST, "has_header must be true or false")
    
    for name in ("fields", "required"):
        if name in request and not is_text_list(request[name]):
            return error_reply(BAD_REQUEST, name + " must be a list of text")
        
    aliases = request.get("aliases", {})
    if not isinstance(aliases, dict) or not all(is_text_list(v) for v in aliases.values()):
        return error_reply(BAD_REQUEST, "aliases must map each field to a list of text")
    
    fields = request.get("fields", [])
    if len({clean(field) for field in fields}) != len(fields):
        return error_reply(DUPLICATE_COLUMN, "fields lists the same field more than once")
    
    return None

def read_rows(path):
    """Return a list of (line_number, cells) for every line that is not blank."""
    with open(path, newline="", encoding="utf-8-sig") as file:
        reader = csv.reader(file)
        return [(reader.line_num, cells) for cells in reader
                if any(cell.strip() for cell in cells)]


def make_header(first_row, has_header):
    """Return the column names: the file's own, or col_1, col_2, ... if it has none."""
    if has_header:
        return [cell.strip() for cell in first_row]
    return ["col_" + str(number + 1) for number in range(len(first_row))]


def find_header(header, field, aliases):
    """Return the index of the column that matches field or one of its aliases, or None."""
    wanted = [clean(field)] + [clean(alias) for alias in aliases]
    for index, name in enumerate(header):
        if clean(name) in wanted:
            return index
    return None


def choose_columns(header, fields, aliases, has_header):
    """Return (chosen, missing). chosen is a list of (field, index); missing is the first
    field that could not be found, or None."""
    if not fields:
        return [(name, index) for index, name in enumerate(header)], None
    chosen = []
    for position, field in enumerate(fields):
        if has_header:
            index = find_header(header, field, aliases.get(field, []))
        else:
            index = position if position < len(header) else None
        if index is None:
            return chosen, field
        chosen.append((field, index))
    return chosen, None


def row_problem(cells, width, chosen, required):
    """Return the reason a row cannot be imported, or None if it is fine."""
    if len(cells) != width:
        return "Expected " + str(width) + " columns but found " + str(len(cells))
    for field, index in chosen:
        if field in required and cells[index].strip() == "":
            return field + " is blank"
    return None


def build_items(rows, width, chosen, required):
    """Return (items, skipped) for the data rows."""
    items = []
    skipped = []
    for line, cells in rows:
        reason = row_problem(cells, width, chosen, required)
        if reason:
            skipped.append({"row": line, "reason": reason})
        else:
            items.append({field: cells[index].strip() for field, index in chosen})
    return items, skipped


def import_file(request):
    """Run one import and return the reply."""
    has_header = request.get("has_header", True)
    try:
        rows = read_rows(request["path"])
    except FileNotFoundError:
        return error_reply(FILE_NOT_FOUND, "File not found: " + request["path"])
    except (OSError, UnicodeDecodeError, csv.Error) as problem:
        return error_reply(UNREADABLE_FILE, "Could not read the file: " + str(problem))
    if not rows:
        return error_reply(EMPTY_FILE, "The file is empty")

    header = make_header(rows[0][1], has_header)
    data_rows = rows[1:] if has_header else rows
    chosen, missing = choose_columns(header, request.get("fields", []),
                                     request.get("aliases", {}), has_header)
    if missing:
        return error_reply(MISSING_COLUMN, "Column not found: " + missing)

    columns_used = {field: header[index] for field, index in chosen}
    required = request.get("required", [])
    unknown = [name for name in required if name not in columns_used]
    if unknown:
        return error_reply(BAD_REQUEST, "required names a field that is not imported: " + unknown[0])

    names = [clean(name) for name in header]
    if len(set(names)) != len(names):
        return error_reply(DUPLICATE_COLUMN, "The file has two columns with the same name")

    used_positions = [index for _, index in chosen]
    ignored = [name for index, name in enumerate(header) if index not in used_positions]
    items, skipped = build_items(data_rows, len(header), chosen, required)
    return ok_reply(columns_used, ignored, items, skipped)


def handle_request(request):
    """Look at one request and return the reply (a dictionary)."""
    problem = find_problem(request)
    if problem:
        return problem
    return import_file(request)


def reply_for_message(message):
    """Turn one received text message into a reply dictionary."""
    try:
        return handle_request(json.loads(message))
    except json.JSONDecodeError:
        return error_reply(BAD_REQUEST, "Request must be valid JSON text")
    except Exception as problem:
        return error_reply(BAD_REQUEST, "Something went wrong: " + str(problem))


def main(): # pragma: no cover
    context = zmq.Context()
    socket = context.socket(zmq.REP)
    socket.bind("tcp://*:" + str(PORT))
    print("Data Importer microservice is running on port " + str(PORT))
    print("Press the Control key and the C key together to stop it.")

    try:
        while True:
            # Wait up to half a second so Control and C can stop the program on Windows.
            if socket.poll(500) == 0:
                continue
            message = socket.recv_string()
            print("REQUEST  received: " + shorten(message))
            reply = reply_for_message(message)
            socket.send_string(json.dumps(reply))
            print("RESPONSE sent:     " + shorten(json.dumps(reply)))
            print()
    except KeyboardInterrupt:
        print("Data Importer microservice stopped.")
    finally:
        socket.close()
        context.term()


def describe_reply(reply): # pragma: no cover
    """Make a short summary of a reply for the message in the window."""
    if reply["status"] == "ok":
        return ("ok, " + str(len(reply["items"])) + " items, "
                + str(len(reply["skipped"])) + " skipped")
    return "error, code = " + reply["code"]


if __name__ == "__main__": # pragma: no cover
    main()