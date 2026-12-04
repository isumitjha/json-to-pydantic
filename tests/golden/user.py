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
