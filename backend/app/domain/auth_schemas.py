from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.domain.profile_preparation.schemas import UserRead


class RegisterRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str = Field(..., max_length=255, description="Unique email address")
    password: str = Field(..., min_length=6, description="User password")
    full_name: str = Field(..., min_length=1, max_length=255, description="Full name")
    accept_terms: bool = Field(
        ...,
        description="Explicit acceptance of ScholarPal Terms of Service",
    )


class LoginRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str = Field(..., description="User email address")
    password: str = Field(..., description="User password")


class TokenResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str = Field(..., description="Short-lived JWT access token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(..., description="Token expiry in seconds")
    user: UserRead = Field(..., description="Authenticated user profile")


class RefreshTokenResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str = Field(..., description="Newly issued short-lived JWT access token")
    token_type: str = Field(default="bearer", description="Token type")
    expires_in: int = Field(..., description="Token expiry in seconds")


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message: str = Field(..., description="Response message")


class OAuthLinkRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    link_token: str = Field(..., min_length=1, description="Signed pending OAuth link token")
    password: str = Field(
        ..., min_length=1, description="Existing account password to prove ownership"
    )


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email: str = Field(..., max_length=255, description="Account email address")


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    token: str = Field(..., min_length=1, description="Password reset token")
    new_password: str = Field(..., min_length=6, description="New account password")


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    current_password: str = Field(..., min_length=1, description="Current account password")
    new_password: str = Field(..., min_length=6, description="New account password")


class OAuthCompleteRegistrationRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    signup_token: str = Field(..., min_length=1, description="Signed pending OAuth signup token")
    full_name: str | None = Field(default=None, max_length=255, description="Student full name")
    accept_terms: bool = Field(
        ..., description="Explicit acceptance of ScholarPal Terms of Service"
    )


class OAuthProvidersStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    google: bool = Field(..., description="Whether Sign in with Google is configured")
    apple: bool = Field(..., description="Whether Sign in with Apple is configured")
