from __future__ import annotations

from datetime import datetime
from typing import Literal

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


class LinkedOAuthAccountItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: Literal["google", "apple"] = Field(..., description="External OAuth provider")
    linked: bool = Field(..., description="Whether this provider is linked to the user's account")
    provider_email: str | None = Field(
        default=None, description="Verified email reported by the linked provider"
    )
    linked_at: datetime | None = Field(
        default=None, description="Timestamp when the provider was linked"
    )


class LinkedOAuthAccountsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    has_password: bool = Field(..., description="Whether the account has a local password set")
    providers_available: OAuthProvidersStatusResponse = Field(
        ..., description="Which external OAuth providers are configured on this deployment"
    )
    accounts: list[LinkedOAuthAccountItem] = Field(
        ..., description="Link status for Google and Apple for the authenticated user"
    )


class OAuthLinkStartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    authorize_url: str = Field(..., description="Provider authorization URL to redirect browser to")
