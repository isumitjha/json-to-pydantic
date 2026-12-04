import ast
import io
import itertools
import json
import os
import re
import subprocess
import sys
import warnings
from datetime import date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from json_to_pydantic import cli
from json_to_pydantic.cli import BASEMODEL_ATTRIBUTES, literal, main, singular, string_type

GOLDEN = Path(__file__).parent / "golden"
CASES = {"user": "User", "posts": "Model", "keys": "Model"}


def generate(tmp_path, capsys, document, *args):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert main([str(path), *args]) == 0
    return capsys.readouterr().out


def models(source):
    namespace = {}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        exec(source, namespace)  # noqa: S102 - running the generated models is the test
    return namespace


def assert_round_trip(source, document, class_name="Model"):
    model = models(source)[class_name].model_validate_json(json.dumps(document))
    assert model.model_dump(mode="json", by_alias=True, exclude_unset=True) == document


def ruff(*args, source):
    command = [sys.executable, "-m", "ruff", *args, "--isolated", "-"]
    return subprocess.run(
        command, input=source, capture_output=True, text=True, timeout=60, check=False
    )


@pytest.mark.parametrize("case", CASES)
def test_golden_output(case, capsys):
    assert main([str(GOLDEN / f"{case}.json"), "--class-name", CASES[case]]) == 0
    assert capsys.readouterr().out == (GOLDEN / f"{case}.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("case", CASES)
def test_golden_models_validate_their_sample(case):
    document = json.loads((GOLDEN / f"{case}.json").read_text(encoding="utf-8"))
    assert_round_trip((GOLDEN / f"{case}.py").read_text(encoding="utf-8"), document, CASES[case])


@pytest.mark.parametrize(
    "document",
    [
        {},
        [],
        42,
        None,
        [1, 2.5, "x", None, True],
        [[1], [], [[2.5]]],
        {"rows": [{"a": 1}, {"b": [None]}, {"a": None, "b": []}]},
        {"quote\"'": 1, "back\\slash": 2, "new\nline": 3, " ": 4, "": 5, "名前": 6},
        {"str": "a", "list": [1], "int": 1.5, "Any": None, "Field": {"Field": 1}},
        {"model_config": {}, "model_dump": 1, "model_fields": 2, "copy": 3, "_": 4, "__v": 5},
        {"Owner": {"Owner": {"login": "x"}}, "owners": [{"Owner": None}]},
        {"ﬁle": 1, "none": {"a": 1}},
    ],
)
def test_generated_models_validate_the_input(tmp_path, capsys, document):
    assert_round_trip(generate(tmp_path, capsys, document), document)


def test_keys_are_never_executed(tmp_path, capsys):
    # Unescaped, each key would close its string literal and call exit(3).
    document = {"a\", description=exit(3), title=\"b'''": 1, 'a\', title=exit(3), b=\'c"""': 2}
    assert_round_trip(generate(tmp_path, capsys, document), document)


def test_list_items_are_merged_and_missing_keys_become_optional(tmp_path, capsys):
    document = {"users": [{"id": 1, "nick": "a", "age": 30}, {"id": 2.5, "nick": None}, {"id": 3}]}
    source = generate(tmp_path, capsys, document)
    assert (
        "class User(BaseModel):\n"
        "    id: float\n"
        "    nick: str | None = None\n"
        "    age: int | None = None\n"
    ) in source


def test_null_makes_a_type_nullable_but_still_required(tmp_path, capsys):
    source = generate(tmp_path, capsys, {"a": None, "b": [1, None], "c": [{"d": "x"}, {"d": None}]})
    assert "    a: Any\n    b: list[int | None]\n" in source
    assert "    d: str | None\n" in source


def test_identical_shapes_share_a_class_and_different_ones_get_numbered(tmp_path, capsys):
    document = {
        "author": {"name": "a"},
        "editor": {"author": {"name": "b"}},
        "reviewer": {"author": {"id": 1}},
        "owner": {"author": {"id": "x"}},
    }
    source = generate(tmp_path, capsys, document)
    assert source.count("class Author(BaseModel):") == 1
    assert "class Editor(BaseModel):\n    author: Author\n" in source
    assert "class Reviewer(BaseModel):\n    author: Author2\n" in source
    assert "class Owner(BaseModel):\n    author: Author3\n" in source


def test_keys_that_give_the_same_name_are_numbered(tmp_path, capsys):
    document = {"-": 1, ".": 2, "field_2": 3, "user-id": 4, "user_id": 5}
    source = generate(tmp_path, capsys, document)
    assert (
        '    field: int = Field(alias="-")\n'
        '    field_3: int = Field(alias=".")\n'
        "    field_2: int\n"
        '    user_id_2: int = Field(alias="user-id")\n'
        "    user_id: int\n"
    ) in source
    assert_round_trip(source, document)


def test_many_keys_that_give_the_same_name(tmp_path, capsys):
    # 4096 keys without letters or digits: each one becomes `field`.
    document = {"".join(chars): 0 for chars in itertools.product("-.", repeat=12)}
    source = generate(tmp_path, capsys, document)
    names = re.findall(r"^    (\w+): int", source, flags=re.MULTILINE)
    assert names == ["field", *(f"field_{number}" for number in range(2, 4097))]


def test_several_samples_merge_into_one_model(tmp_path, capsys):
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text('{"id": 1, "phone": "555-0100", "tags": []}')
    second.write_text('{"id": 2, "email": null, "tags": ["new"]}')
    assert main([str(first), str(second)]) == 0
    source = capsys.readouterr().out
    assert source.endswith(
        "class Model(BaseModel):\n"
        "    id: int\n"
        "    phone: str | None = None\n"
        "    tags: list[str]\n"
        "    email: Any = None\n"
    )
    for path in (first, second):
        assert_round_trip(source, json.loads(path.read_text()))


FORMATTED = {
    "id": "123e4567-e89b-12d3-a456-426614174000",
    "created_at": "2025-03-01T10:00:00Z",
    "date": "2025-03-01",
    "shipped": [None, "2025-03-02T08:30:00+05:30"],
    "mixed": ["2025-03-01", "2025-03-01T10:00:00Z"],
    "text": ["2025-03-01", "hello"],
    "not_a_date": "2025-02-30",
}


def test_detect_formats_types_dates_datetimes_and_uuids(tmp_path, capsys):
    source = generate(tmp_path, capsys, FORMATTED, "--detect-formats")
    assert source.startswith(
        "from datetime import date, datetime\nfrom uuid import UUID\n\nfrom pydantic import "
    )
    assert (
        "    id: UUID\n"
        "    created_at: datetime\n"
        '    date_: date = Field(alias="date")\n'
        "    shipped: list[datetime | None]\n"
        "    mixed: list[str]\n"
        "    text: list[str]\n"
        "    not_a_date: str\n"
    ) in source
    assert_round_trip(source, FORMATTED)


def test_formats_are_not_detected_by_default(tmp_path, capsys):
    source = generate(tmp_path, capsys, FORMATTED)
    assert source.startswith("from pydantic import BaseModel\n")
    assert "    id: str\n    created_at: str\n    date: str\n" in source


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025-03-01", date),
        ("2025-03-01T10:00:00Z", datetime),
        ("2025-03-01 10:00", datetime),
        ("2025-03-01T10:00:00.123456789+05:30", datetime),
        ("123E4567-E89B-12D3-A456-426614174000", UUID),
        ("2025-02-30", str),
        ("2025-03-01T24:00:00", str),
        ("20250301", str),
        ("123e4567e89b12d3a456426614174000", str),
        ("2025-03-01 is a Saturday", str),
    ],
)
def test_string_formats_are_ones_pydantic_accepts(text, expected):
    assert string_type(text) == expected.__name__
    assert isinstance(TypeAdapter(expected).validate_json(json.dumps(text)), expected)


def test_frozen_and_forbid_extra_apply_to_every_model(tmp_path, capsys):
    document = [{"id": 1, "user-name": "a", "tags": [{"k": "v"}], "meta": {}}]
    source = generate(tmp_path, capsys, document, "--frozen", "--forbid-extra")
    options = 'frozen=True, extra="forbid"'
    assert (
        f"class Tag(BaseModel):\n    model_config = ConfigDict({options})\n\n    k: str\n" in source
    )
    assert f"class Meta(BaseModel):\n    model_config = ConfigDict({options})\n\n\n" in source
    assert f"    model_config = ConfigDict(populate_by_name=True, {options})\n" in source
    assert source.endswith(
        "class Model(RootModel):\n"
        "    model_config = ConfigDict(frozen=True)\n\n"
        "    root: list[ModelItem]\n"
    )
    assert ruff("format", "--check", source=source).returncode == 0
    assert_round_trip(source, document)
    model = models(source)["Model"]
    with pytest.raises(ValidationError, match="frozen_instance"):
        model.model_validate(document).root[0].id = 2
    with pytest.raises(ValidationError, match="extra_forbidden"):
        model.model_validate([{**document[0], "tags": [{"k": "v", "x": 1}]}])


def test_class_name_names_the_root_and_its_list_items(tmp_path, capsys):
    source = generate(tmp_path, capsys, [{"id": 1}], "--class-name", "Users")
    assert "class User(BaseModel):\n    id: int\n" in source
    assert source.endswith("class Users(RootModel):\n    root: list[User]\n")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Users", "User"),
        ("Categories", "Category"),
        ("Addresses", "Address"),
        ("Matches", "Match"),
        ("Status", "StatusItem"),
        ("Data", "DataItem"),
        ("Model", "ModelItem"),
    ],
)
def test_list_item_class_names(name, expected):
    assert singular(name) == expected


def test_every_basemodel_attribute_is_reserved():
    assert {name for name in dir(BaseModel) if not name.startswith("_")} <= BASEMODEL_ATTRIBUTES


def test_output_is_valid_and_lint_clean(tmp_path, capsys):
    document = {
        "a-rather-long-key-that-needs-an-alias-and-does-not-fit-on-one-line": [{"v": 1}, {}],
        "an_even_longer_field_name_that_is_still_a_valid_python_identifier": {"nested": None},
        "mixed": [{"id": 1}, [1], "s", 1.5, True, None, [{"id": "x", "children": [[]]}]],
    }
    source = generate(tmp_path, capsys, document)
    assert_round_trip(source, document)
    for case in (source, *(path.read_text(encoding="utf-8") for path in GOLDEN.glob("*.py"))):
        lint = ruff("check", "--extend-select", "B,I,SIM,UP", "--ignore", "E501", source=case)
        assert lint.returncode == 0, lint.stdout


def test_output_does_not_depend_on_hash_seed(tmp_path):
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"b": [{"x": 1}, {"y": [None, "s", 1]}], "a": {"z": True}}))
    outputs = {
        subprocess.run(
            [sys.executable, "-m", "json_to_pydantic.cli", str(path)],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outputs) == 1


def test_reads_standard_input(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'\xef\xbb\xbf{"a": 1}')))
    assert main(["-"]) == 0
    assert capsys.readouterr().out.endswith("class Model(BaseModel):\n    a: int\n")


def test_integers_of_any_length_are_typed(tmp_path, monkeypatch, capsys):
    data = b'{"big": -' + b"9" * 5000 + b', "small": 1.5}'
    path = tmp_path / "input.json"
    path.write_bytes(data)
    assert main([str(path)]) == 0
    assert capsys.readouterr().out.endswith("    big: int\n    small: float\n")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert main([str(path), "-"]) == 0
    assert capsys.readouterr().out.endswith("    big: int\n    small: float\n")


@pytest.mark.parametrize("keys", [1, 20_000])  # output that is buffered, or written at once
def test_output_closed_early_exits_quietly(tmp_path, keys):
    path = tmp_path / "input.json"
    path.write_text(json.dumps({f"key{i}": i for i in range(keys)}))
    reader, writer = os.pipe()
    os.close(reader)  # as `head` does once it has read enough
    result = subprocess.run(
        [sys.executable, "-m", "json_to_pydantic.cli", str(path)],
        stdout=writer,
        stderr=subprocess.PIPE,
        timeout=60,
        check=False,
    )
    os.close(writer)
    assert (result.returncode, result.stderr) == (141, b"")


def fail(capsys, *argv):
    with pytest.raises(SystemExit) as exc:
        main(list(argv))
    assert exc.value.code == 2
    return capsys.readouterr().err


def test_invalid_json_reports_where(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text('{"a": 1,\n "b": }\n')
    assert fail(capsys, str(path)) == (
        f"json-to-pydantic: {path}: invalid JSON at line 2, column 7: Expecting value\n"
    )


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"", "is empty"),
        (b" \n\t", "is empty"),
        (b"\xef\xbb\xbf", "is empty"),
        (b'{"a": "\xff"}', "is not UTF-8 text"),
        (b"[" * 102 + b"]" * 102, "is nested more than 100 levels deep"),
        (b"[" * 100_000 + b"]" * 100_000, "is nested more than 100 levels deep"),
    ],
)
def test_unusable_input_exits_two(tmp_path, monkeypatch, capsys, data, problem):
    path = tmp_path / "input.json"
    path.write_bytes(data)
    assert fail(capsys, str(path)) == f"json-to-pydantic: {path} {problem}\n"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert fail(capsys, "-") == f"json-to-pydantic: <stdin> {problem}\n"


def test_errors_name_the_sample_they_come_from(tmp_path, capsys):
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_text("{}")
    bad.write_text("{")
    assert fail(capsys, str(good), str(bad)).startswith(f"json-to-pydantic: {bad}: invalid JSON")


def test_input_over_the_size_limit_exits_two(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "MAX_BYTES", 8)
    path = tmp_path / "input.json"
    path.write_text('{"a": 1234}')
    assert "is larger than" in fail(capsys, str(path))


@pytest.mark.parametrize("name", ["missing.json", "."])
def test_unreadable_files_exit_two(tmp_path, monkeypatch, capsys, name):
    monkeypatch.chdir(tmp_path)
    assert fail(capsys, name).startswith(f"json-to-pydantic: cannot read {name}: ")


@pytest.mark.parametrize(
    "name", ["my-model", "2Fast", "class", "Field", "str", "ＢaseModel", "Ａddress"]
)
def test_unusable_class_names_are_rejected(capsys, name):
    assert "cannot be used as a class name" in fail(capsys, "-", "--class-name", name)


@pytest.mark.parametrize(
    "text", ["plain", 'say "hi"', "it's", "both ' and \"", "back\\slash", "tab\tnul\x00 ", ""]
)
def test_literal_is_a_python_string_with_the_same_text(text):
    assert ast.literal_eval(literal(text)) == text
