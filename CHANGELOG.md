# Changelog

Notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0]

### Added

- Accept several sample files and merge them into one model; keys missing from some samples become optional.
- `--detect-formats` types ISO 8601 dates and datetimes and UUID strings as `date`, `datetime` and `UUID`.
- `--frozen` and `--forbid-extra` add `frozen=True` and `extra="forbid"` to the `model_config` of every generated model.

## [0.1.0]

### Added

- Generate Pydantic v2 models from a JSON file or standard input: one class per object shape, named after its key, and a `RootModel` for top-level arrays and scalars.
- Merge the items of a list into one type, so keys missing from some items become optional; `null` makes a type nullable and mixed types become unions.
- Give keys that cannot be field names a safe snake_case name with `Field(alias=...)`.
- Print deterministic output that passes `ruff check`.
- Exit with code 2 and a one-line message when the input cannot be read, is empty, is not valid JSON, is larger than 8 MiB or is nested more than 100 levels deep.
- Exit with code 141 and no traceback when the reader of the output stops early, as `head` does.
