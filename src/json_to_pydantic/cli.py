"""Generate Pydantic v2 models from sample JSON documents."""

import argparse
import json
import keyword
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from importlib.metadata import version

MAX_BYTES = 8 * 1024 * 1024  # a parsed document takes many times its size in memory
MAX_DEPTH = 100
FORMATS = ("date", "datetime", "UUID")
SCALARS = ("bool", "int", "float", "str", *FORMATS)
# Names the generated module uses at the top level; no class may take one.
MODULE_NAMES = frozenset({"Any", "BaseModel", "ConfigDict", "Field", "RootModel", "list", *SCALARS})
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Python 3.14 reads hour 24 as midnight, which Pydantic rejects.
DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]([01]\d|2[0-3]):\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?"
)
UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
PROTECTED = ("model_dump", "model_validate")  # Pydantic warns about fields with these prefixes
# Public attributes of pydantic.BaseModel: a field with one of these names warns or fails.
BASEMODEL_ATTRIBUTES = frozenset(
    {
        "construct",
        "copy",
        "dict",
        "from_orm",
        "json",
        "model_computed_fields",
        "model_config",
        "model_construct",
        "model_copy",
        "model_dump",
        "model_dump_json",
        "model_extra",
        "model_fields",
        "model_fields_set",
        "model_json_schema",
        "model_parametrized_name",
        "model_post_init",
        "model_rebuild",
        "model_validate",
        "model_validate_json",
        "model_validate_strings",
        "parse_file",
        "parse_obj",
        "parse_raw",
        "schema",
        "schema_json",
        "update_forward_refs",
        "validate",
    }
)


@dataclass
class Shape:
    """Every value seen at one place in the input, merged."""

    count: int = 0
    objects: int = 0
    types: set[str] = field(default_factory=set)
    fields: dict[str, "Shape"] = field(default_factory=dict)
    items: "Shape | None" = None

    def add(self, value: object, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            raise RecursionError  # reported like the JSON parser's own nesting limit
        self.count += 1
        if isinstance(value, dict):
            self.objects += 1
            for key, item in value.items():
                self.fields.setdefault(key, Shape()).add(item, depth + 1)
        elif isinstance(value, list):
            items = self.items = self.items or Shape()
            for item in value:
                items.add(item, depth + 1)
        elif isinstance(value, str):
            self.types.add(string_type(value))
        else:
            self.types.add(type(value).__name__)  # bool, int, float or NoneType


def string_type(text: str) -> str:
    """date, datetime or UUID for a string in that format, otherwise str."""
    try:
        if DATE.fullmatch(text):
            date.fromisoformat(text)
            return "date"
        if DATETIME.fullmatch(text):
            datetime.fromisoformat(text)
            return "datetime"
    except ValueError:  # out of range, such as February 30
        return "str"
    return "UUID" if UUID.fullmatch(text) else "str"


def literal(text: str) -> str:
    """A string literal, quoted the way ruff format quotes it."""
    quote = "'" if text.count('"') > text.count("'") else '"'
    body = "".join(
        "\\" + char if char in (quote, "\\") else char if char.isprintable() else repr(char)[1:-1]
        for char in text
    )
    return quote + body + quote


def declaration(name: str, annotation: str, optional: bool, alias: str | None) -> str:
    """One field: `= None` when optional, Field(alias=...) when the key had to be renamed."""
    line = f"    {name}: {annotation}"
    if alias is not None:
        default = "default=None, " if optional else ""
        return f"{line} = Field({default}alias={literal(alias)})"
    return f"{line} = None" if optional else line


def pascal(key: str) -> str:
    """A class name for a key: billing_address -> BillingAddress."""
    name = "".join(word[0].upper() + word[1:] for word in re.findall(r"[A-Za-z0-9]+", key))
    return name if name[:1].isalpha() else f"Model{name}"


def singular(name: str) -> str:
    """A class name for the items of a list: Users -> User, Categories -> Category."""
    if name.endswith("ies") and len(name) > 4:
        return name[:-3] + "y"
    if name.endswith(("sses", "xes", "ches", "shes")):
        return name[:-2]
    if name.endswith("s") and not name.endswith(("ss", "us", "is")) and len(name) > 1:
        return name[:-1]
    return name + "Item"


def plain(key: str) -> bool:
    """Whether a key can be a field name as it is."""
    return (
        key.isidentifier()
        and unicodedata.normalize("NFKC", key) == key  # Python normalizes identifiers
        and not keyword.iskeyword(key)
        and not key.startswith("_")  # Pydantic treats these as private attributes
        and not key.startswith(PROTECTED)
    )


def snake(key: str) -> str:
    """A field name for a key that cannot be one: Content-Type -> content_type."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower())
    name = "_".join(words) or "field"
    return f"field_{name}" if name[0].isdigit() or name.startswith(PROTECTED) else name


@dataclass
class Writer:
    """The classes and imports of the generated module."""

    class_names: set[str]
    formats: bool = False
    frozen: bool = False
    forbid_extra: bool = False
    classes: list[str] = field(default_factory=list)
    defined: dict[tuple[str, str], str] = field(default_factory=dict)
    numbers: dict[str, int] = field(default_factory=dict)  # the last number given to each name
    pydantic: set[str] = field(default_factory=set)
    stdlib: set[str] = field(default_factory=set)

    def annotation(self, shape: Shape, name: str, optional: bool = False) -> str:
        """The type of the values in `shape`; an object among them becomes class `name`."""
        types = [self.model(shape, name)] if shape.objects else []
        if shape.items is not None:
            types.append(f"list[{self.annotation(shape.items, singular(name))}]")
        scalars = shape.types - {"int"} if "float" in shape.types else shape.types
        # A format is only kept when every string seen here has it.
        found = scalars & set(FORMATS)
        if found and (not self.formats or len(found) > 1 or "str" in scalars):
            scalars = scalars - found | {"str"}
        self.stdlib |= scalars & set(FORMATS)
        types += [scalar for scalar in SCALARS if scalar in scalars]
        if not types:  # only nulls, or the items of empty lists
            self.stdlib.add("Any")
            return "Any"
        if optional or "NoneType" in shape.types:
            types.append("None")
        return " | ".join(types)

    def model(self, shape: Shape, name: str) -> str:
        """Define a class for an object shape, or reuse an identical one, and return its name."""
        body = self.body(shape)
        if (name, body) not in self.defined:
            unique, number = name, self.numbers.get(name, 1)
            while unique in self.class_names or keyword.iskeyword(unique):
                number += 1
                unique = f"{name}{number}"
            self.numbers[name] = number
            self.class_names.add(unique)
            self.defined[name, body] = unique
            self.define(unique, "BaseModel", body)
        return self.defined[name, body]

    def body(self, shape: Shape) -> str:
        optional = {key: child.count < shape.objects for key, child in shape.fields.items()}
        annotations = {
            key: self.annotation(child, pascal(key), optional[key])
            for key, child in shape.fields.items()
        }
        # A field that binds a name its class body refers to would break the annotations.
        reserved = BASEMODEL_ATTRIBUTES | {"ConfigDict", "Field"}
        reserved |= {word for text in annotations.values() for word in re.findall(r"\w+", text)}
        verbatim = {key for key in shape.fields if plain(key) and key not in reserved}
        taken = {*reserved, *verbatim}
        names: dict[str, str] = {}
        numbers: dict[str, int] = {}  # the last number given to each name
        for key in shape.fields:
            name = key
            if key not in verbatim:
                stem = snake(key)
                name = f"{stem}_" if stem in reserved or keyword.iskeyword(stem) else stem
                number = numbers.get(stem, 1)
                while name in taken:
                    number += 1
                    name = f"{stem}_{number}"
                numbers[stem] = number
                taken.add(name)
            names[key] = name
        lines = [
            declaration(name, annotations[key], optional[key], None if key == name else key)
            for key, name in names.items()
        ]
        aliased = any(key != name for key, name in names.items())
        if aliased:
            self.pydantic.add("Field")
        options = ["populate_by_name=True"] * aliased + ["frozen=True"] * self.frozen
        options += ['extra="forbid"'] * self.forbid_extra
        return self.block(lines, options)

    def block(self, lines: list[str], options: list[str]) -> str:
        """A class body: model_config first, when there are options, then the fields."""
        if options:
            self.pydantic.add("ConfigDict")
            config = f"    model_config = ConfigDict({', '.join(options)})"
            lines = [config, "", *lines] if lines else [config]
        return "\n".join(lines) or "    pass"

    def define(self, name: str, base: str, body: str) -> None:
        self.pydantic.add(base)
        self.classes.append(f"class {name}({base}):\n{body}")


def render(
    root: Shape,
    class_name: str,
    formats: bool = False,
    frozen: bool = False,
    forbid_extra: bool = False,
) -> str:
    """Python source with models for every value merged into `root`."""
    writer = Writer({*MODULE_NAMES, class_name}, formats, frozen, forbid_extra)
    if root.objects == root.count:
        writer.define(class_name, "BaseModel", writer.body(root))
    else:
        annotation = writer.annotation(root, class_name)
        # Pydantic does not allow `extra` on a RootModel.
        body = writer.block(
            [declaration("root", annotation, False, None)], ["frozen=True"] * frozen
        )
        writer.define(class_name, "RootModel", body)
    stdlib = [
        f"from {module} import {', '.join(sorted(names & writer.stdlib))}"
        for module, names in (
            ("datetime", {"date", "datetime"}),
            ("typing", {"Any"}),
            ("uuid", {"UUID"}),
        )
        if names & writer.stdlib
    ]
    imports = [f"from pydantic import {', '.join(sorted(writer.pydantic))}"]
    if stdlib:
        imports.insert(0, "\n".join(stdlib))
    return "\n\n".join(imports) + "\n\n\n" + "\n\n\n".join(writer.classes) + "\n"


def load(parser: argparse.ArgumentParser, name: str, root: Shape) -> None:
    """Merge the JSON document in a file, or in standard input for "-", into `root`."""
    label = "<stdin>" if name == "-" else name
    try:
        if name == "-":
            data = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with open(name, "rb") as file:
                data = file.read(MAX_BYTES + 1)
    except OSError as exc:
        parser.exit(2, f"json-to-pydantic: cannot read {label}: {exc.strerror or exc}\n")
    if len(data) > MAX_BYTES:
        parser.exit(2, f"json-to-pydantic: {label} is larger than {MAX_BYTES >> 20} MiB\n")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        parser.exit(2, f"json-to-pydantic: {label} is not UTF-8 text\n")
    if not text.strip():
        parser.exit(2, f"json-to-pydantic: {label} is empty\n")
    try:
        # Only the type of a number matters, and int() refuses more than 4300 digits.
        root.add(json.loads(text, parse_int=lambda _: 0))
    except json.JSONDecodeError as exc:
        parser.exit(
            2,
            f"json-to-pydantic: {label}: invalid JSON at line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}\n",
        )
    except RecursionError:
        parser.exit(2, f"json-to-pydantic: {label} is nested more than {MAX_DEPTH} levels deep\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="json-to-pydantic",
        description="Print Pydantic v2 models that validate sample JSON documents.",
        epilog="Exit status: 0 on success, 2 if the input cannot be read or is not JSON.",
    )
    parser.add_argument(
        "files",
        nargs="+",
        metavar="FILE",
        help="a JSON file, or - for standard input; several samples are merged into one model",
    )
    parser.add_argument(
        "--class-name",
        default="Model",
        metavar="NAME",
        help="name of the root model (default: %(default)s)",
    )
    parser.add_argument(
        "--detect-formats",
        action="store_true",
        help="type ISO 8601 dates and datetimes and UUID strings as date, datetime and UUID",
    )
    parser.add_argument(
        "--frozen", action="store_true", help="make models reject attribute assignment"
    )
    parser.add_argument(
        "--forbid-extra", action="store_true", help="make models reject keys they do not define"
    )
    parser.add_argument(
        "--version", action="version", version=version("isumitjha-json-to-pydantic")
    )
    args = parser.parse_args(argv)
    name = args.class_name
    if (
        not name.isidentifier()
        or unicodedata.normalize("NFKC", name) != name  # Python would read it as another name
        or keyword.iskeyword(name)
        or name in MODULE_NAMES
    ):
        parser.error(f"--class-name {name!r} cannot be used as a class name")
    root = Shape()
    for file in args.files:
        load(parser, file, root)
    try:
        sys.stdout.write(render(root, name, args.detect_formats, args.frozen, args.forbid_extra))
        sys.stdout.flush()
    except BrokenPipeError:  # the reader, such as `head`, stopped early
        # Python flushes standard output again at exit, which would fail the same way.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141  # what a shell reports for a process ended by SIGPIPE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
