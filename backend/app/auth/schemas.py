from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, StringConstraints


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=1024)


class Registration(Credentials):
    full_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


class VerifyEmail(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")


class AccessToken(BaseModel):
    access_token: str
    token_type: str = "bearer"
