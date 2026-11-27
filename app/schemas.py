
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

    @field_validator("local_patient_id")
    @classmethod
    def normalize_local_patient_id(cls, value: str | None) -> str | None:
        if value is None:
            return None

        value = " ".join(value.split()).upper()

        return value or None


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
            r"^(department_lead|clinician|nurse|technician|pharmacist|"
            r"administrative_staff|medical_records_officer|"
            r"laboratory_technician|radiologist|blood_bank_technician|"
            r"physiotherapist|surgeon|emergency_clinician|"
            r"finance_officer|accountant|cashier)$"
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

# ---------------------------------------------------------------------
# Interdepartmental service-request configuration schemas
# ---------------------------------------------------------------------

class ServiceRequestTypeCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    requires_patient: bool = False
    requires_encounter: bool = False

    @field_validator("code")
    @classmethod
    def normalize_request_type_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("name")
    @classmethod
    def normalize_request_type_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Request type name is required.")
        return value

    @field_validator("description")
    @classmethod
    def normalize_request_type_description(cls, value: str) -> str:
        return value.strip()


class ServiceRequestTypeResponse(BaseModel):
    id: int
    hospital_id: int
    code: str
    name: str
    description: str
    requires_patient: bool
    requires_encounter: bool
    is_active: bool


class ServiceRequestRouteCreateRequest(BaseModel):
    source_department_id: int = Field(gt=0)
    destination_department_id: int = Field(gt=0)


class ServiceRequestRouteResponse(BaseModel):
    id: int
    hospital_id: int
    request_type_id: int
    source_department_id: int
    destination_department_id: int
    is_active: bool


class ServiceRequestPermissionCreateRequest(BaseModel):
    department_id: int = Field(gt=0)
    
    role: Literal[
    "department_lead",
    "clinician",
    "nurse",
    "technician",
    "pharmacist",
    "administrative_staff",
    "medical_records_officer",
    "laboratory_technician",
    "radiologist",
    "blood_bank_technician",
    "physiotherapist",
    "surgeon",
    "emergency_clinician",
]

    action: Literal[
        "create",
        "acknowledge",
        "process",
        "respond",
        "complete",
        "reject",
        "cancel",
    ]
    is_allowed: bool = True


class ServiceRequestPermissionResponse(BaseModel):
    id: int
    hospital_id: int
    request_type_id: int
    department_id: int
    role: str
    action: str
    is_allowed: bool

class ServiceRequestCreateRequest(BaseModel):
    route_id: int = Field(gt=0)
    patient_hospital_link_id: int | None = Field(default=None, gt=0)
    encounter_id: int | None = Field(default=None, gt=0)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    summary: str = Field(min_length=3, max_length=1000)
    due_at: datetime | None = None

    @field_validator("summary")
    @classmethod
    def normalize_service_request_summary(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("A request summary is required.")
        return value


class ServiceRequestTransitionRequest(BaseModel):
    action: Literal[
        "acknowledge",
        "process",
        "respond",
        "complete",
        "reject",
        "cancel",
    ]
    note: str = Field(default="", max_length=1000)

    @field_validator("note")
    @classmethod
    def normalize_service_request_note(cls, value: str) -> str:
        return " ".join(value.split())


class ServiceRequestAssignRequest(BaseModel):
    assigned_to_user_id: int = Field(gt=0)


class ServiceRequestResponse(BaseModel):
    id: int
    hospital_id: int
    route_id: int
    patient_hospital_link_id: int | None
    encounter_id: int | None
    created_by_user_id: int
    assigned_to_user_id: int | None
    priority: str
    status: str
    summary: str
    requested_at: datetime
    due_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime


class ServiceRequestEventResponse(BaseModel):
    id: int
    service_request_id: int
    actor_user_id: int
    event_type: str
    previous_status: str | None
    new_status: str | None
    note: str
    created_at: datetime

# ---------------------------------------------------------------------
# Medical Records schemas
# ---------------------------------------------------------------------

class MedicalRecordSearchItem(BaseModel):
    patient_link_id: int
    patient_uid: str
    patient_name: str
    local_patient_id: str | None
    link_status: str
    linked_at: datetime


class MedicalRecordEncounterSummary(BaseModel):
    id: int
    department_id: int
    department_name: str
    encounter_type: str
    status: str
    scheduled_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class MedicalRecordResponse(BaseModel):
    patient_link_id: int
    hospital_id: int
    patient_uid: str
    patient_name: str
    local_patient_id: str | None
    link_status: str
    linked_at: datetime
    encounters: list[MedicalRecordEncounterSummary]


class MedicalRecordNumberUpdateRequest(BaseModel):
    local_patient_id: str = Field(min_length=1, max_length=80)

    @field_validator("local_patient_id")
    @classmethod
    def normalize_local_patient_id(cls, value: str) -> str:
        value = " ".join(value.split()).upper()

        if not value:
            raise ValueError("Medical Record Number cannot be empty.")

        return value


# ---------------------------------------------------------------------
# Department clinical module schemas
# ---------------------------------------------------------------------

from typing import Any


class ClinicalModuleCreateRequest(BaseModel):
    department_id: int = Field(gt=0)
    record_type: str = Field(min_length=2, max_length=50)
    patient_hospital_link_id: int | None = Field(default=None, gt=0)
    encounter_id: int | None = Field(default=None, gt=0)
    service_request_id: int | None = Field(default=None, gt=0)
    title: str = Field(min_length=2, max_length=180)
    details: dict[str, Any]
    priority: Literal["low", "normal", "high", "urgent"] = "normal"

    @field_validator("record_type")
    @classmethod
    def normalize_record_type(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("A record title is required.")
        return value


class ClinicalModuleUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=180)
    details: dict[str, Any] | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None

    @field_validator("title")
    @classmethod
    def normalize_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("A record title cannot be empty.")
        return value


class ClinicalModuleTransitionRequest(BaseModel):
    action: Literal[
        "submit",
        "process",
        "verify",
        "complete",
        "reject",
        "cancel",
    ]
    note: str = Field(default="", max_length=1000)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str) -> str:
        return " ".join(value.split())


class ClinicalModuleRecordResponse(BaseModel):
    id: int
    hospital_id: int
    module_code: str
    record_type: str
    department_id: int
    patient_hospital_link_id: int | None
    encounter_id: int | None
    service_request_id: int | None
    created_by_user_id: int
    assigned_to_user_id: int | None
    verified_by_user_id: int | None
    title: str
    details: dict[str, Any]
    priority: str
    status: str
    verified_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ClinicalModuleEventResponse(BaseModel):
    id: int
    record_id: int
    actor_user_id: int
    event_type: str
    previous_status: str | None
    new_status: str | None
    note: str
    created_at: datetime

# ---------------------------------------------------------------------
# Hospital finance schemas. Amounts are integer minor units (kobo).
# ---------------------------------------------------------------------

class FinanceInvoiceItemCreateRequest(BaseModel):
    department_id: int = Field(gt=0)
    clinical_module_record_id: int | None = Field(default=None, gt=0)
    description: str = Field(min_length=2, max_length=240)
    quantity: int = Field(default=1, ge=1, le=10000)
    unit_price_minor: int = Field(ge=0, le=2_000_000_000)

    @field_validator("description")
    @classmethod
    def normalize_finance_description(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Description is required.")
        return value


class FinanceInvoiceCreateRequest(BaseModel):
    patient_hospital_link_id: int = Field(gt=0)
    description: str = Field(default="", max_length=500)
    due_at: datetime | None = None
    discount_minor: int = Field(default=0, ge=0, le=2_000_000_000)
    items: list[FinanceInvoiceItemCreateRequest] = Field(min_length=1, max_length=100)


class FinanceAllocationInput(BaseModel):
    invoice_item_id: int = Field(gt=0)
    amount_minor: int = Field(gt=0, le=2_000_000_000)


class FinanceManualPaymentCreateRequest(BaseModel):
    invoice_id: int = Field(gt=0)
    amount_minor: int = Field(gt=0, le=2_000_000_000)
    payment_method: Literal["cash", "bank_transfer", "pos"]
    external_reference: str = Field(min_length=2, max_length=120)
    allocations: list[FinanceAllocationInput] = Field(min_length=1, max_length=100)


class FinancePaystackInitializeRequest(BaseModel):
    amount_minor: int = Field(gt=0, le=2_000_000_000)
    allocations: list[FinanceAllocationInput] = Field(min_length=1, max_length=100)


class FinanceExpenseCreateRequest(BaseModel):
    department_id: int | None = Field(default=None, gt=0)
    patient_hospital_link_id: int | None = Field(default=None, gt=0)
    category: str = Field(min_length=2, max_length=80)
    description: str = Field(min_length=2, max_length=500)
    vendor: str = Field(default="", max_length=180)
    amount_minor: int = Field(gt=0, le=2_000_000_000)
    incurred_at: datetime | None = None

    @field_validator("category", "description", "vendor")
    @classmethod
    def normalize_finance_text(cls, value: str) -> str:
        return " ".join(value.split())


class FinanceExpensePaymentRequest(BaseModel):
    payment_reference: str = Field(min_length=2, max_length=120)


class FinanceInvoiceResponse(BaseModel):
    id: int
    hospital_id: int
    patient_hospital_link_id: int
    invoice_number: str
    currency: str
    subtotal_minor: int
    discount_minor: int
    total_minor: int
    paid_minor: int
    balance_minor: int
    status: str
    description: str
    issued_at: datetime | None
    due_at: datetime | None
    created_at: datetime
    items: list[dict[str, Any]]


class FinancePaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hospital_id: int
    invoice_id: int
    patient_hospital_link_id: int
    provider: str
    payment_method: str
    provider_reference: str
    external_reference: str
    amount_minor: int
    currency: str
    status: str
    paid_at: datetime | None
    created_at: datetime


class FinanceExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hospital_id: int
    department_id: int | None
    patient_hospital_link_id: int | None
    category: str
    description: str
    vendor: str
    amount_minor: int
    currency: str
    status: str
    payment_reference: str
    created_by_user_id: int
    approved_by_user_id: int | None
    paid_by_user_id: int | None
    incurred_at: datetime
    approved_at: datetime | None
    paid_at: datetime | None
    created_at: datetime
