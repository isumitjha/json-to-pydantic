# json-to-pydantic

[![CI](https://github.com/isumitjha/json-to-pydantic/actions/workflows/ci.yml/badge.svg)](https://github.com/isumitjha/json-to-pydantic/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

You have a JSON response or a test fixture and want typed Pydantic v2 models for it. Writing nested models by hand is slow, and it is easy to miss a key that only some list items have, or a value that is sometimes `null`. `json-to-pydantic` reads one or more sample documents and prints a model for every object in them, ready to save as a module. It only parses the input and prints source code: nothing from the input is imported or executed, and keys are always escaped before they appear in the output.

## Install

Requires Python 3.13+. No third-party dependencies; the code it generates needs Python 3.10+ and Pydantic 2.

```sh
uv tool install git+https://github.com/isumitjha/json-to-pydantic
```

## Usage

```console
$ cat user.json
{
  "id": 1024,
  "name": "Jane Doe",
  "email": "jane@example.com",
  "is-active": true,
  "address": {"street": "1 Main St", "city": "Springfield", "zip": "12345"},
  "orders": [
    {
      "id": "A-1001",
      "total": 25,
      "shipped_at": "2025-03-01T10:00:00Z",
      "items": [{"sku": "NB-01", "quantity": 2}]
    },
    {
      "id": "A-1002",
      "total": 12.5,
      "shipped_at": null,
      "items": [],
      "coupon": "WELCOME10"
    }
  ],
  "tags": ["beta", "newsletter"]
}
$ json-to-pydantic user.json --class-name User
from pydantic import BaseModel, ConfigDict, Field


class Address(BaseModel):
    street: str
    city: str
    zip: str


class Item(BaseModel):
    sku: str
    quantity: int


class Order(BaseModel):
    id: str
    total: float
    shipped_at: str | None
    items: list[Item]
    coupon: str | None = None


class User(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: int
    name: str
    email: str
    is_active: bool = Field(alias="is-active")
    address: Address
    orders: list[Order]
    tags: list[str]
```

Pass `-` to read standard input, for example `curl -s https://api.example.com/users/1 | json-to-pydantic - > models.py`. `--class-name` names the root model (default `Model`). The models validate the samples they came from, and `model_dump(by_alias=True)` gives back the original keys.

One response rarely shows every field. Pass several samples to build one model from all of them, for example `json-to-pydantic user-*.json`. They are merged the same way as the items of a list: a key that some samples lack becomes optional, and a value that is `null` in one sample and a string in another becomes `str | None`.

`--detect-formats` types strings in ISO 8601 date or datetime format, and UUIDs, as `date`, `datetime` or `UUID`. In the example above it turns `shipped_at` into `datetime | None`.

`--forbid-extra` makes every model reject keys it does not define (`extra="forbid"`), which turns the models into a strict check of the API's contract, for example in tests. `--frozen` makes instances reject attribute assignment (`frozen=True`); lists inside them can still be changed. Both go into the `model_config` of every class; a `RootModel` only gets `frozen`, because Pydantic does not allow `extra` on it.

The output is deterministic and passes `ruff check`. Each field is on one line, so long ones are not wrapped; run your formatter (for example `ruff format`) over the file if you want them wrapped.

| Exit code | Meaning |
| --------- | ------- |
| 0 | Models were printed |
| 2 | The input could not be read, was empty, was not valid JSON, or was too large or too deeply nested |
| 141 | Standard output was closed before all models were printed, for example by `head` |

## How types are inferred

- `true`/`false` become `bool`, whole numbers `int`, other numbers `float`, and strings `str`. A key that holds both whole and decimal numbers becomes `float`.
- `null` makes a type nullable (`str | None`); the field stays required, because the key was present. A key that is only ever `null` becomes `Any`.
- Each object becomes a class named after its key in PascalCase: `billing_address` gives `BillingAddress`. The items of a list take the singular (`orders` gives `Order`, `categories` gives `Category`), or an `Item` suffix when there is no plural to remove (`data` gives `DataItem`).
- All items of a list are merged into one type. Objects in a list become one class with every key seen in any item; a key that some items lack becomes optional, `T | None = None`. Items of different kinds give a union such as `list[int | str]`, and an empty list gives `list[Any]`.
- Objects under the same key that end up with identical classes share one class. If their shapes differ, the second class gets a number, such as `Author2`.
- A key that is not a usable field name keeps its original spelling as an alias: `user-id`, `Content-Type`, `class`, `_id` or `2fa` become `user_id`, `content_type`, `class_`, `id` and `field_2fa` with `Field(alias="...")`, and so do names that would clash with Pydantic (`json`, `model_config`) or with a type the class uses. If another key already has that name, a number is added: next to a `user_id` key, `user-id` becomes `user_id_2`. Classes with aliases set `populate_by_name=True`, so both spellings work when you create a model.
- With `--detect-formats`, a string field becomes `date` (`2025-03-01`), `datetime` (`2025-03-01T10:00:00Z`, with optional seconds, fraction and UTC offset) or `UUID` (`123e4567-e89b-12d3-a456-426614174000`) when every string seen there has that format. Anything else, including a mix of dates and datetimes, stays `str`.
- A top-level array or scalar becomes a `RootModel`.

## Limitations

- A model is only as complete as its samples. A key present in every sample is required, and a value that happens to be `null` everywhere is typed `Any`. Pass more samples to cover more cases.
- Enums and numeric timestamps are not detected, and without `--detect-formats` every string is `str`.
- Differently shaped objects under the same key are not merged across the document; they get separate, numbered classes.
- The singular is a simple suffix rule, so a key like `series` gives `Sery`. Rename classes as you like after generating.
- A sample larger than 8 MiB or nested more than 100 levels deep is rejected. Parsed JSON takes many times its size in memory: up to about 700 MB for 8 MiB of input.

## Alternatives

[datamodel-code-generator](https://github.com/koxudaxi/datamodel-code-generator) is the established tool in this space. Prefer it when you have a JSON Schema or OpenAPI document: a schema states the real types, formats, enums and required keys, which a sample can only hint at, and it supports many more output styles. It can also start from sample JSON by inferring a schema first. `json-to-pydantic` is smaller in scope: no dependencies, one sample in, readable Pydantic v2 code out.

## Development

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run ty check
uv run pytest
```

`tests/golden/` holds sample inputs with their expected output; the tests also run the generated code against Pydantic and check it with Ruff. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
