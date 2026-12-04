from pydantic import BaseModel, ConfigDict, Field


class Json(BaseModel):
    raw: str


class Owner(BaseModel):
    login: str


class Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    user_id: int = Field(alias="user-id")
    id_2: str = Field(alias="_id")
    class_: str = Field(alias="class")
    content_type: str = Field(alias="Content-Type")
    field_2fa: bool = Field(alias="2fa")
    type: str = Field(alias="@type")
    json_: Json = Field(alias="json")
    field_model_dump: str = Field(alias="model_dump")
    owner: Owner = Field(alias="Owner")
    str_: str = Field(alias="str")
    label: str
    名前: str
    say_hi: str = Field(alias='say "hi"')
    id: int
