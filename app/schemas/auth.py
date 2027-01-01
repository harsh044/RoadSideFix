from uuid import UUID
from pydantic import BaseModel, EmailStr, Field


class SignupRequest(BaseModel):
    name: str = Field(
        min_length=2,
        max_length=100,
    )

    email: EmailStr | None = None

    phone: str = Field(
        min_length=10,
        max_length=20,
    )
    otp: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )


class SendOtpRequest(BaseModel):
    phone: str = Field(
        min_length=10,
        max_length=20,
    )


class VerifyOtpRequest(BaseModel):
    phone: str = Field(
        min_length=10,
        max_length=20,
    )
    otp: str = Field(
        min_length=6,
        max_length=6,
        pattern=r"^\d{6}$",
    )
    name: str | None = Field(default=None, min_length=2, max_length=100)
    email: EmailStr | None = None
    role: str = "customer"


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class UserResponse(BaseModel):
    id: UUID
    name: str
    email: EmailStr | None
    phone: str
    role: str
    is_active: bool

    model_config = {
        "from_attributes": True
    }