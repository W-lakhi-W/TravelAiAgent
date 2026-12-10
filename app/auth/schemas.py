"""Public authentication request and response contracts."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.travel import UserRead


class AuthSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RefreshRequest(AuthSchema):
    refresh_token: str = Field(min_length=20, max_length=4096)


class TokenResponse(AuthSchema):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(gt=0)


class RegisterResponse(AuthSchema):
    user: UserRead


class LogoutResponse(AuthSchema):
    message: str = "Logged out"


__all__ = ["LogoutResponse", "RefreshRequest", "RegisterResponse", "TokenResponse"]
