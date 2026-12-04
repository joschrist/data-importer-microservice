# Data Importer Microservice

Reads a CSV file and returns its rows as a list of dictionaries, so another
program can load data without writing its own file reading. It knows nothing
about the program that calls it: the caller says which fields it wants.
Runs on ZeroMQ (REP socket) on port 3252. It only reads files; it never
writes or changes them.

## Running the service

Requires Python 3 and pyzmq.

```
python -m pip install -r requirements.txt
python data_importer_service.py
```

Press the Control key and the C key together to stop it.

## How to REQUEST data

Connect a ZeroMQ REQ socket to `tcp://localhost:3252`, turn your request
into JSON text, and send it. Send one request at a time. The service sends
back exactly one reply for each request.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `action` | string | yes | Must be `"import_file"` |
| `path` | string | yes | Full path of the CSV file |
| `has_header` | true or false | no | Whether the first row holds column names. Default `true` |
| `fields` | list of strings | no | The fields you want back, each listed once. If left out, every column is returned |
| `aliases` | object | no | Other column names that count as a field, such as `{"title": ["name"]}` |
| `required` | list of strings | no | Fields that must not be blank. A row with a blank one is skipped |

Example request:

```python
import json, zmq

socket = zmq.Context().socket(zmq.REQ)
socket.connect("tcp://localhost:3252")

request = {
    "action": "import_file",
    "path": r"C:\data\books.csv",
    "fields": ["title", "type"],
    "aliases": {"title": ["name"]},
    "required": ["title"],
}
socket.send_string(json.dumps(request))
```

## How to RECEIVE data

The reply is JSON text. Parse it with `json.loads`.

```python
reply = json.loads(socket.recv_string())
print(reply)
```

### When the import worked

```json
{
  "status": "ok",
  "columns_used": {"title": "title", "type": "type"},
  "ignored_columns": ["publisher"],
  "items": [
    {"title": "Dune", "type": "book"},
    {"title": "Hades", "type": "game"}
  ],
  "skipped": [
    {"row": 4, "reason": "title is blank"},
    {"row": 5, "reason": "Expected 3 columns but found 2"}
  ]
}
```

| Field | Meaning |
|---|---|
| `columns_used` | For each field you got, the column name it came from in the file |
| `ignored_columns` | Columns in the file that were not used |
| `items` | One dictionary per imported row, with the fields as keys |
| `skipped` | Rows that could not be imported: the row's line number in the file, and why |

### When something went wrong

```json
{"status": "error", "code": "FILE_NOT_FOUND", "message": "File not found: C:\\data\\nope.csv"}
```

Check `code` to decide what to do. The `message` is for people to read and
may change.

| Code | When |
|---|---|
| `BAD_REQUEST` | The request is not a JSON object, the text is not valid JSON, `action` is not `"import_file"`, an option has the wrong kind of value, `required` names a field that is not being imported, or an unexpected error happened |
| `MISSING_FIELD` | `path` is missing, empty, or not a string |
| `FILE_NOT_FOUND` | No file exists at `path` |
| `UNREADABLE_FILE` | The file exists but could not be read, for example it is not UTF-8 text, or `path` is a folder |
| `EMPTY_FILE` | The file has no rows at all (a file with only blank lines counts as empty) |
| `MISSING_COLUMN` | A field in `fields` has no matching column in the file |
| `DUPLICATE_COLUMN` | `fields` lists the same field more than once, or the file has two columns with the same name (capitalization and spaces around names are ignored) |

## How columns are chosen

1. **No `fields` given:** every column is returned, named by its header. With
   `has_header` set to `false` the columns are named `col_1`, `col_2`, and so on.
2. **`fields` given, file has a header:** each field is matched to a column
   by name. Capitalization and spaces around the name are ignored. A column
   whose name matches one of the field's `aliases` also counts. The aliases
   key must be written exactly as the field is in `fields`.
3. **`fields` given, `has_header` is `false`:** the fields are taken in order:
   the first field is the first column, and so on. Extra columns are ignored.

Two columns in the file count as having the same name if they match after
capitalization and spaces are ignored (`Title` and `title`). This is an error
even if you did not ask for either column, because the service cannot tell
which one you meant.

Columns that are not used are listed in `ignored_columns`.

## How rows are handled

- Every value is returned as text, with spaces at both ends removed. The
  service never converts values to numbers or checks them. That is up to the
  program that calls it.
- A row is skipped and reported in `skipped` if it has a different number of
  cells than the header, or if a field in `required` is blank.
- `row` is the line number in the file, so you can open the file and go
  straight to it. The header is line 1.
- Lines with nothing in them are ignored and are not reported.
- A file with only a header returns `ok` with an empty `items` list.

## Order of checks

If a request has more than one problem, the first one found is reported:

1. The request is not a JSON object: `BAD_REQUEST`
2. `action` is not `"import_file"`: `BAD_REQUEST`
3. `path` is missing, empty, or not a string: `MISSING_FIELD`
4. `has_header` is not true or false: `BAD_REQUEST`
5. `fields` or `required` is not a list of text: `BAD_REQUEST`
6. `aliases` is not an object whose values are lists of text: `BAD_REQUEST`
7. `fields` lists the same field more than once: `DUPLICATE_COLUMN`
8. The file cannot be found: `FILE_NOT_FOUND`
9. The file cannot be read: `UNREADABLE_FILE`
10. The file has no rows: `EMPTY_FILE`
11. The file has two columns with the same name: `DUPLICATE_COLUMN`
12. A requested field has no column: `MISSING_COLUMN`
13. `required` names a field that is not being imported: `BAD_REQUEST`

## Limits

- CSV only, with commas between values, saved as UTF-8. A byte-order mark at
  the start, as Excel adds, is handled.
- `path` must be reachable from the computer the service runs on. A relative
  path is read from the folder the service was started in, so use full paths.
- The whole file is read into memory, so very large files use a lot of memory.

## Tests

```
python -m pip install pytest pytest-cov
pytest --cov=data_importer_service --cov-report=term-missing
```

The `main` function (the part that listens on the socket) is excluded from
the coverage figure with `# pragma: no cover`, because unit tests cannot
reach it. The stress test runs it against the real service instead. Start
the service in one terminal, then in another:

```
python stress_data_importer.py
```