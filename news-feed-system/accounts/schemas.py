from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, EmailStr, Field, SecretStr, StringConstraints, field_validator

Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{2,29}$")]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=600)]


class Registration(BaseModel):
    username: Username
    email: EmailStr
    password: Annotated[SecretStr, Field(min_length=12, max_length=128)]


class Login(BaseModel):
    identifier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class EmailAddress(BaseModel):
    email: EmailStr


class VerifyEmail(EmailAddress):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class User(BaseModel):
    id: UUID
    username: str
    email: EmailStr


class Session(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: User
    onboarding_required: bool


class SessionIdentity(BaseModel):
    user_id: UUID
    username: str
    display_name: str | None


class SessionDetails(SessionIdentity):
    email: EmailStr
    avatar_url: str | None
    google_linked: bool
    onboarding_required: bool
    first_generation_job_id: UUID | None


class PreferenceInput(BaseModel):
    description: Description | None = None
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("Use an IANA timezone such as Asia/Kolkata") from exc
        return value


class Preferences(BaseModel):
    description: str
    timezone: str
    next_run_at: AwareDatetime
    pending_plan_at: AwareDatetime | None


class OnboardingResult(Preferences):
    job_id: UUID
