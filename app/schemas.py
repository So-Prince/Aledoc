
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
class EncounterCreateRequest(BaseModel):
    patient_uid: str = Field(min_length=5, max_length=40)
    department_id: int = Field(gt=0)
    encounter_type: str = Field(default="general", min_length=2, max_length=60)
    scheduled_at: datetime | None = None
    administrative_note: str = Field(default="", max_length=2000)


class EncounterUpdateRequest(BaseModel):
    status: Literal["scheduled", "in_progress", "completed", "cancelled"] | None = None
    attending_clinician_email: EmailStr | None = None
    administrative_note: str | None = Field(default=None, max_length=2000)


class EncounterResponse(BaseModel):
    id: int
    patient_uid: str
    patient_name: str
    department_id: int
    department_name: str
    hospital_id: int
    created_by_user_id: int
    encounter_type: str
    status: str
    scheduled_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    administrative_note: str
    created_at: datetime
    updated_at: datetime


class CareTeamAssignmentRequest(BaseModel):
    email: EmailStr
    responsibility: str = Field(
        default="care_team_member",
        min_length=2,
        max_length=80,
    )


class CareTeamAssignmentResponse(BaseModel):
    id: int
    encounter_id: int
    user_id: int
    staff_name: str
    staff_email: EmailStr
    responsibility: str
    is_active: bool
    assigned_at: datetime


class ClinicalNoteCreateRequest(BaseModel):
    note_type: Literal["clinical", "progress", "assessment", "nursing", "technical"] = "clinical"
    content: str = Field(min_length=1, max_length=20000)

    @field_validator("content")
    @classmethod
    def validate_note_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Clinical note content cannot be empty.")
        return value


class ClinicalNoteResponse(BaseModel):
    id: int
    encounter_id: int
    author_user_id: int
    author_name: str
    note_type: str
    content: str
    created_at: datetime


class ObservationCreateRequest(BaseModel):
    observation_type: Literal[
        "temperature",
        "blood_pressure",
        "pulse",
        "respiratory_rate",
        "oxygen_saturation",
        "weight",
        "height",
        "blood_glucose",
        "other",
    ]
    value: str = Field(min_length=1, max_length=120)
    unit: str = Field(default="", max_length=30)
    measured_at: datetime | None = None

    @field_validator("value")
    @classmethod
    def validate_observation_value(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Observation value is required.")
        return value


class ObservationResponse(BaseModel):
    id: int
    encounter_id: int
    recorded_by_user_id: int
    recorder_name: str
    observation_type: str
    value: str
    unit: str
    measured_at: datetime
    created_at: datetime


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Name is required.")
        return value


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r"^[0-9]{6}$")

class StaffActivationRequest(BaseModel):
    email: EmailStr


class StaffActivationVerifyRequest(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r"^[0-9]{6}$")
    new_password: str = Field(min_length=12, max_length=128)

class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r"^[0-9]{6}$")
    new_password: str = Field(min_length=12, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    patient_uid: str
    name: str
    email: EmailStr
    role: str
    language: str
    email_verified: bool


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class HospitalSummary(BaseModel):
    id: int
    name: str
    area: str
    membership_role: str


class AddMemberRequest(BaseModel):
    email: EmailStr
    role: str = Field(pattern=r"^(hospital_admin|doctor|staff|referral_coordinator)$")


class LinkPatientRequest(BaseModel):
    patient_uid: str = Field(min_length=5, max_length=40)
    local_patient_id: str | None = Field(default=None, max_length=80)


class PatientLinkResponse(BaseModel):
    id: int
    patient_uid: str
    patient_name: str
    local_patient_id: str | None
    status: str


class ReferralCreateRequest(BaseModel):
    patient_uid: str = Field(min_length=5, max_length=40)
    to_hospital_id: int = Field(gt=0)
    reason: str = Field(min_length=5, max_length=10000)


class ReferralConsentRequest(BaseModel):
    consent: bool


class ReferralResponseRequest(BaseModel):
    decision: str = Field(pattern=r"^(accepted|declined)$")
    response_note: str = Field(default="", max_length=3000)


class ReferralView(BaseModel):
    id: int
    patient_uid: str
    patient_name: str
    from_hospital_id: int
    to_hospital_id: int
    reason: str
    status: str
    patient_consent_at: str | None
    response_note: str
    created_at: str


class NotificationView(BaseModel):
    id: int
    hospital_id: int | None
    event_type: str
    title: str
    message: str
    resource_type: str | None
    resource_id: int | None
    is_read: bool
    created_at: str


class DepartmentCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)

    @field_validator("name")
    @classmethod
    def clean_department_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Department name is required.")
        return value


class DepartmentResponse(BaseModel):
    id: int
    hospital_id: int
    name: str
    description: str
    is_active: bool


class DepartmentAssignmentCreateRequest(BaseModel):
    email: EmailStr
    role: str = Field(
        pattern=(
            r"^(department_lead|clinician|nurse|technician|"
            r"pharmacist|administrative_staff)$"
        )
    )


class DepartmentAssignmentResponse(BaseModel):
    id: int
    department_id: int
    user_id: int
    staff_name: str
    staff_email: EmailStr
    role: str
    is_active: bool
