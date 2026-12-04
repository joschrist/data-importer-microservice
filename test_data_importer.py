import pytest

import data_importer_service as svc


@pytest.fixture
def make_csv(tmp_path):
    def make(text, name="data.csv"):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return str(path)
    return make


def run(path, **options):
    return svc.handle_request({"action": "import_file", "path": path, **options})


# ---- the card criteria --------------------------------------------------

def test_import_csv_gives_three_items(make_csv):
    reply = run(make_csv("title,type\nDune,book\nHades,game\nAbbey Road,album\n"))
    assert reply["status"] == "ok"
    assert len(reply["items"]) == 3
    assert reply["items"][0] == {"title": "Dune", "type": "book"}


def test_blank_required_field_is_skipped_and_reported(make_csv):
    reply = run(make_csv("title,type\nDune,book\n,game\nAbbey Road,album\n"), required=["title"])
    assert len(reply["items"]) == 2
    assert reply["skipped"] == [{"row": 3, "reason": "title is blank"}]


def test_fields_limit_the_columns_and_report_the_rest(make_csv):
    reply = run(make_csv("name,price,qty\nTea,3,10\n"), fields=["name", "price"])
    assert reply["items"] == [{"name": "Tea", "price": "3"}]
    assert reply["ignored_columns"] == ["qty"]


def test_no_fields_returns_every_column(make_csv):
    reply = run(make_csv("a,b,c\n1,2,3\n"))
    assert reply["items"] == [{"a": "1", "b": "2", "c": "3"}]


def test_aliases_map_a_header_to_a_field(make_csv):
    reply = run(make_csv("Name\nDune\n"), fields=["title"], aliases={"title": ["name"]})
    assert reply["items"] == [{"title": "Dune"}]
    assert reply["columns_used"] == {"title": "Name"}


# ---- errors --------------------------------------------------------------

def test_missing_file():
    assert run("no_such_file.csv")["code"] == svc.FILE_NOT_FOUND


def test_empty_file(make_csv):
    assert run(make_csv(""))["code"] == svc.EMPTY_FILE


def test_requested_field_not_in_file(make_csv):
    assert run(make_csv("a,b\n1,2\n"), fields=["price"])["code"] == svc.MISSING_COLUMN


@pytest.mark.parametrize("bad_request, code", [
    ([1, 2], svc.BAD_REQUEST),
    ({"action": "banana"}, svc.BAD_REQUEST),
    ({"action": "import_file"}, svc.MISSING_FIELD),
    ({"action": "import_file", "path": "x.csv", "fields": "title"}, svc.BAD_REQUEST),
])
def test_bad_requests(bad_request, code):
    assert svc.handle_request(bad_request)["code"] == code


def test_message_that_is_not_json():
    assert svc.reply_for_message("not json")["code"] == svc.BAD_REQUEST
    

def test_duplicate_names_in_fields_are_rejected(make_csv):
    reply = run(make_csv("title,type\nDune,book\n"), fields=["title", "title"])
    assert reply["code"] == svc.DUPLICATE_COLUMN


def test_duplicate_column_names_in_file_are_rejected(make_csv):
    reply = run(make_csv("a,a\n1,2\n"))
    assert reply["code"] == svc.DUPLICATE_COLUMN


def test_names_that_differ_only_in_case_are_rejected(make_csv):
    reply = run(make_csv("Title,title\nDune,book\n"))
    assert reply["code"] == svc.DUPLICATE_COLUMN


# ---- bad option values --------------------------------------------------

@pytest.mark.parametrize("options", [
    {"has_header": "yes"},                 # not true/false
    {"required": "title"},                 # not a list
    {"aliases": ["name"]},                 # not a dictionary
    {"aliases": {"title": "name"}},        # value is not a list
])
def test_bad_option_values(options):
    reply = svc.handle_request({"action": "import_file", "path": "x.csv", **options})
    assert reply["code"] == svc.BAD_REQUEST


# ---- files without a header ---------------------------------------------

def test_no_header_no_fields_uses_numbered_columns(make_csv):
    reply = run(make_csv("Dune,book\nHades,game\n"), has_header=False)
    assert reply["items"] == [{"col_1": "Dune", "col_2": "book"},
                              {"col_1": "Hades", "col_2": "game"}]


def test_no_header_with_fields_uses_position(make_csv):
    reply = run(make_csv("Dune,book\nHades,game\n"), has_header=False, fields=["title", "type"])
    assert reply["items"][0] == {"title": "Dune", "type": "book"}
    assert reply["columns_used"] == {"title": "col_1", "type": "col_2"}


def test_no_header_more_fields_than_columns(make_csv):
    reply = run(make_csv("Dune,book\n"), has_header=False, fields=["a", "b", "c"])
    assert reply["code"] == svc.MISSING_COLUMN


# ---- forgiving headers ---------------------------------------------------

def test_header_capitalization_and_spaces_are_ignored(make_csv):
    reply = run(make_csv(" TITLE , Type \nDune,book\n"), fields=["title", "type"])
    assert reply["items"] == [{"title": "Dune", "type": "book"}]


# ---- rows -----------------------------------------------------------------

def test_row_with_wrong_number_of_cells_is_skipped(make_csv):
    reply = run(make_csv("a,b\n1\n"))
    assert reply["items"] == []
    assert reply["skipped"] == [{"row": 2, "reason": "Expected 2 columns but found 1"}]


def test_comma_inside_quotes_is_one_value(make_csv):
    reply = run(make_csv('title\n"Dune, Part One"\n'))
    assert reply["items"] == [{"title": "Dune, Part One"}]


def test_blank_lines_are_ignored_and_row_numbers_stay_true(make_csv):
    reply = run(make_csv("title,type\nDune,book\n\n,game\n"), required=["title"])
    assert len(reply["items"]) == 1
    assert reply["skipped"] == [{"row": 4, "reason": "title is blank"}]


def test_header_only_file_is_ok_with_no_items(make_csv):
    reply = run(make_csv("title,type\n"))
    assert reply["status"] == "ok"
    assert reply["items"] == []


def test_byte_order_mark_is_dropped(tmp_path):
    path = tmp_path / "excel.csv"
    path.write_text("title\nDune\n", encoding="utf-8-sig")   # adds the invisible mark
    reply = run(str(path))
    assert reply["columns_used"] == {"title": "title"}


# ---- file and option errors ------------------------------------------------

def test_file_that_is_not_utf8(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_bytes(b"title\n\xff\xfe\n")
    assert run(str(path))["code"] == svc.UNREADABLE_FILE


def test_path_that_is_a_folder(tmp_path):
    assert run(str(tmp_path))["code"] == svc.UNREADABLE_FILE


def test_required_names_a_field_that_is_not_imported(make_csv):
    reply = run(make_csv("title,type\nDune,book\n"), fields=["title"], required=["type"])
    assert reply["code"] == svc.BAD_REQUEST


# ---- unexpected error ----------------------------------------------------

def test_unexpected_error_becomes_an_error_reply(monkeypatch):
    def explode(request):
        raise Exception("boom")

    monkeypatch.setattr(svc, "handle_request", explode)
    reply = svc.reply_for_message('{"action": "import_file", "path": "x.csv"}')
    assert reply["code"] == svc.BAD_REQUEST
    assert "boom" in reply["message"]