from datetime import datetime, timezone
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.ext.compiler import compiles

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)


from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base

class NormalizedMRN(FunctionElement):
    type = String()
    inherit_cache = True


@compiles(NormalizedMRN)
def compile_normalized_mrn(element, compiler, **kw):
    column = compiler.process(
        list(element.clauses)[0],
        **kw
    )
    return f"lower(trim({column}))"


@compiles(NormalizedMRN, "postgresql")
def compile_normalized_mrn_postgresql(element, compiler, **kw):
    column = compiler.process(
        list(element.clauses)[0],
        **kw
    )
    return f"lower(TRIM(BOTH FROM {column}))"
def utcnow():
    # Store UTC as naive datetimes consistently because the SQL columns use timezone=False.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_uid: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(30), default="patient", nullable=False)
    language: Mapped[str] = mapped_column(String(12), default="en", nullable=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class EmailOTP(Base):
    __tablename__ = "email_otps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True, nullable=False)
    purpose: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    otp_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)


class SessionToken(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)


class AuthRateLimit(Base):
    __tablename__ = "auth_rate_limits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bucket_key: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)


class Hospital(Base):
    __tablename__ = "hospitals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    area: Mapped[str] = mapped_column(String(180), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class HospitalMembership(Base):
    __tablename__ = "hospital_memberships"
    __table_args__ = (UniqueConstraint("user_id", "hospital_id", name="uq_membership_user_hospital"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class PatientHospitalLink(Base):
    __tablename__ = "patient_hospital_links"
    __table_args__ = (
    UniqueConstraint("patient_id", "hospital_id", name="uq_patient_hospital"),
    UniqueConstraint(
        "id",
        "hospital_id",
        name="uq_patient_hospital_link_id_hospital",
    ),
)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    local_patient_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


# A non-empty MRN must be unique within its hospital.
# Null and empty MRNs are allowed until one is assigned.
Index(
    "uq_patient_hospital_mrn_normalized",
    PatientHospitalLink.hospital_id,
    NormalizedMRN(PatientHospitalLink.local_patient_id),
    unique=True,
    postgresql_where=text(
        "local_patient_id IS NOT NULL AND trim(local_patient_id) <> ''"
    ),
    sqlite_where=text(
        "local_patient_id IS NOT NULL AND trim(local_patient_id) <> ''"
    ),
)

class Referral(Base):
    __tablename__ = "referrals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    from_hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), index=True, nullable=False)
    to_hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), index=True, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="awaiting_consent", nullable=False)
    patient_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    response_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipient_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id"), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id"), index=True, nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    outcome: Mapped[str] = mapped_column(String(20), default="success", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint(
            "hospital_id",
            "name",
            name="uq_department_hospital_name",
        ),
        UniqueConstraint(
    "id",
    "hospital_id",
    name="uq_department_id_hospital",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(
        String(1000),
        default="",
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


class StaffDepartmentAssignment(Base):
    __tablename__ = "staff_department_assignments"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "department_id",
            name="uq_staff_department_assignment",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    department_id: Mapped[int] = mapped_column(
        ForeignKey("departments.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

class PatientEncounter(Base):
    __tablename__ = "patient_encounters"

    __table_args__ = (
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            [
                "patient_hospital_links.id",
                "patient_hospital_links.hospital_id",
            ],
            name="fk_patient_encounter_link_hospital",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
    "id",
    "patient_hospital_link_id",
    "hospital_id",
    name="uq_encounter_id_patient_link_hospital",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    patient_hospital_link_id: Mapped[int] = mapped_column(
    Integer,
    index=True,
    nullable=False,
)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    department_id: Mapped[int] = mapped_column(
        ForeignKey("departments.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    created_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    attending_clinician_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    encounter_type: Mapped[str] = mapped_column(
        String(60),
        default="general",
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="scheduled",
        nullable=False,
    )

    scheduled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )

    administrative_note: Mapped[str] = mapped_column(
        Text,
        default="",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class EncounterCareTeam(Base):
    __tablename__ = "encounter_care_team"

    __table_args__ = (
        UniqueConstraint(
            "encounter_id",
            "user_id",
            name="uq_encounter_care_team_user",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    encounter_id: Mapped[int] = mapped_column(
        ForeignKey("patient_encounters.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    assigned_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    responsibility: Mapped[str] = mapped_column(
        String(80),
        default="care_team_member",
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )


class ClinicalNote(Base):
    __tablename__ = "clinical_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    encounter_id: Mapped[int] = mapped_column(
        ForeignKey("patient_encounters.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    author_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    note_type: Mapped[str] = mapped_column(
        String(40),
        default="clinical",
        nullable=False,
    )

    content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


class EncounterObservation(Base):
    __tablename__ = "encounter_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    encounter_id: Mapped[int] = mapped_column(
        ForeignKey("patient_encounters.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    recorded_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    observation_type: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
    )

    value: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    unit: Mapped[str] = mapped_column(
        String(30),
        default="",
        nullable=False,
    )

    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

class ServiceRequestType(Base):
    """
    Hospital-configured category of interdepartmental request.

    Examples include laboratory requests, file retrieval,
    medication review, and equipment requests.
    """

    __tablename__ = "service_request_types"

    __table_args__ = (
        UniqueConstraint(
            "hospital_id",
            "code",
            name="uq_service_request_type_hospital_code",
        ),
        UniqueConstraint(
            "id",
            "hospital_id",
            name="uq_service_request_type_id_hospital",
        ),
        CheckConstraint(
            "requires_encounter = false OR requires_patient = true",
            name="ck_service_request_type_encounter_requires_patient",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    code: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        String(1000),
        default="",
        nullable=False,
    )

    requires_patient: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    requires_encounter: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


class ServiceRequestRoute(Base):
    """
    Defines which department can send a particular request
    type to another department within the same hospital.
    """

    __tablename__ = "service_request_routes"

    __table_args__ = (
        UniqueConstraint(
            "id",
            "hospital_id",
            name="uq_service_request_route_id_hospital",
        ),
        UniqueConstraint(
            "request_type_id",
            "source_department_id",
            "destination_department_id",
            name="uq_service_request_route",
        ),
        ForeignKeyConstraint(
            ["request_type_id", "hospital_id"],
            [
                "service_request_types.id",
                "service_request_types.hospital_id",
            ],
            name="fk_service_request_route_type_hospital",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["source_department_id", "hospital_id"],
            [
                "departments.id",
                "departments.hospital_id",
            ],
            name="fk_service_request_route_source_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["destination_department_id", "hospital_id"],
            [
                "departments.id",
                "departments.hospital_id",
            ],
            name="fk_service_request_route_destination_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "source_department_id <> destination_department_id",
            name="ck_service_request_route_different_departments",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    request_type_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    source_department_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    destination_department_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


class ServiceRequestTypePermission(Base):
    """
    Configurable actions for a department role and request type.

    Actions are stored as controlled strings and validated by
    the service-request API.
    """

    __tablename__ = "service_request_type_permissions"

    __table_args__ = (
        UniqueConstraint(
            "request_type_id",
            "department_id",
            "role",
            "action",
            name="uq_service_request_type_permission",
        ),
        ForeignKeyConstraint(
            ["request_type_id", "hospital_id"],
            [
                "service_request_types.id",
                "service_request_types.hospital_id",
            ],
            name="fk_service_request_permission_type_hospital",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            [
                "departments.id",
                "departments.hospital_id",
            ],
            name="fk_service_request_permission_department_hospital",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    request_type_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    department_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    action: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    is_allowed: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


class ServiceRequest(Base):
    """
    Operational coordination record between two departments.

    Clinical details must remain in their specialized modules.
    """

    __tablename__ = "service_requests"

    __table_args__ = (
        UniqueConstraint(
            "id",
            "hospital_id",
            name="uq_service_request_id_hospital",
        ),
        ForeignKeyConstraint(
            ["route_id", "hospital_id"],
            [
                "service_request_routes.id",
                "service_request_routes.hospital_id",
            ],
            name="fk_service_request_route_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            [
                "patient_hospital_links.id",
                "patient_hospital_links.hospital_id",
            ],
            name="fk_service_request_patient_link_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["encounter_id", "patient_hospital_link_id", "hospital_id"],
            [
                "patient_encounters.id",
                "patient_encounters.patient_hospital_link_id",
                "patient_encounters.hospital_id",
            ],
            name="fk_service_request_encounter_patient_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "encounter_id IS NULL OR patient_hospital_link_id IS NOT NULL",
            name="ck_service_request_encounter_requires_patient_link",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_service_request_priority",
        ),
        CheckConstraint(
            "status IN ('created', 'acknowledged', 'in_progress', "
            "'responded', 'completed', 'cancelled', 'rejected')",
            name="ck_service_request_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    route_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    patient_hospital_link_id: Mapped[int | None] = mapped_column(
        Integer,
        index=True,
        nullable=True,
    )

    encounter_id: Mapped[int | None] = mapped_column(
        Integer,
        index=True,
        nullable=True,
    )

    created_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    assigned_to_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    priority: Mapped[str] = mapped_column(
        String(20),
        default="normal",
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="created",
        nullable=False,
    )

    summary: Mapped[str] = mapped_column(
        String(1000),
        nullable=False,
    )

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )

    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class ServiceRequestEvent(Base):
    """
    Append-only history of service-request actions.
    """

    __tablename__ = "service_request_events"

    __table_args__ = (
        ForeignKeyConstraint(
            ["service_request_id", "hospital_id"],
            [
                "service_requests.id",
                "service_requests.hospital_id",
            ],
            name="fk_service_request_event_request_hospital",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    service_request_id: Mapped[int] = mapped_column(
        Integer,
        index=True,
        nullable=False,
    )

    actor_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )

    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    previous_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    new_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    note: Mapped[str] = mapped_column(
        String(1000),
        default="",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


# ---------------------------------------------------------------------
# Department clinical module records
# ---------------------------------------------------------------------

class ClinicalModuleRecord(Base):
    """
    Typed-by-module clinical/operational record envelope.

    Clinical payloads are validated by module-specific Pydantic rules in
    app/routers/clinical_modules.py. The envelope keeps common ownership,
    tenant, encounter, request, lifecycle and audit relationships in one
    table while avoiding duplicate workflow engines.
    """

    __tablename__ = "clinical_module_records"

    __table_args__ = (
        UniqueConstraint(
            "id",
            "hospital_id",
            name="uq_clinical_module_record_id_hospital",
        ),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_clinical_module_record_department_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            [
                "patient_hospital_links.id",
                "patient_hospital_links.hospital_id",
            ],
            name="fk_clinical_module_record_patient_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["encounter_id", "patient_hospital_link_id", "hospital_id"],
            [
                "patient_encounters.id",
                "patient_encounters.patient_hospital_link_id",
                "patient_encounters.hospital_id",
            ],
            name="fk_clinical_module_record_encounter_patient_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["service_request_id", "hospital_id"],
            ["service_requests.id", "service_requests.hospital_id"],
            name="fk_clinical_module_record_request_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "module_code IN ('doctors', 'nursing', 'laboratory', 'pharmacy', "
            "'radiology', 'blood_bank', 'physiotherapy', 'theatre', 'emergency')",
            name="ck_clinical_module_record_module",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'in_progress', 'verified', "
            "'completed', 'cancelled', 'rejected')",
            name="ck_clinical_module_record_status",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_clinical_module_record_priority",
        ),
        CheckConstraint(
            "encounter_id IS NULL OR patient_hospital_link_id IS NOT NULL",
            name="ck_clinical_module_record_encounter_patient",
        ),
        Index(
            "ix_clinical_module_records_hospital_module_department",
            "hospital_id",
            "module_code",
            "department_id",
        ),
        Index(
            "ix_clinical_module_records_patient_created",
            "patient_hospital_link_id",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    module_code: Mapped[str] = mapped_column(String(30), nullable=False)
    record_type: Mapped[str] = mapped_column(String(50), nullable=False)

    department_id: Mapped[int] = mapped_column(Integer, nullable=False)
    patient_hospital_link_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )
    encounter_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )
    service_request_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )

    created_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    assigned_to_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(String(180), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, nullable=False)

    priority: Mapped[str] = mapped_column(
        String(20),
        default="normal",
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="draft",
        nullable=False,
    )

    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class ClinicalModuleEvent(Base):
    """Append-only lifecycle history for a department module record."""

    __tablename__ = "clinical_module_events"

    __table_args__ = (
        ForeignKeyConstraint(
            ["record_id", "hospital_id"],
            [
                "clinical_module_records.id",
                "clinical_module_records.hospital_id",
            ],
            name="fk_clinical_module_event_record_hospital",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    record_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    actor_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )
    new_status: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )
    note: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        default=utcnow,
        nullable=False,
    )


# ---------------------------------------------------------------------
# Hospital finance: invoices, receipts, allocations, expenses and ledger
# Monetary amounts are stored as integer minor units (NGN kobo).
# ---------------------------------------------------------------------

class FinanceAccount(Base):
    __tablename__ = "finance_accounts"
    __table_args__ = (
        UniqueConstraint("hospital_id", "code", name="uq_finance_account_hospital_code"),
        UniqueConstraint("id", "hospital_id", name="uq_finance_account_id_hospital"),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_finance_account_department_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="ck_finance_account_type",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    department_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class FinanceInvoice(Base):
    __tablename__ = "finance_invoices"
    __table_args__ = (
        UniqueConstraint("hospital_id", "invoice_number", name="uq_finance_invoice_number_hospital"),
        UniqueConstraint("id", "hospital_id", name="uq_finance_invoice_id_hospital"),
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            ["patient_hospital_links.id", "patient_hospital_links.hospital_id"],
            name="fk_finance_invoice_patient_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("subtotal_minor >= 0 AND total_minor >= 0", name="ck_finance_invoice_amounts_nonnegative"),
        CheckConstraint("currency = 'NGN'", name="ck_finance_invoice_currency_ngn"),
        CheckConstraint("status IN ('draft', 'issued', 'partially_paid', 'paid', 'void')", name="ck_finance_invoice_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    patient_hospital_link_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    invoice_number: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    discount_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    issued_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, onupdate=utcnow, nullable=False)


class FinanceInvoiceItem(Base):
    __tablename__ = "finance_invoice_items"
    __table_args__ = (
        UniqueConstraint("id", "hospital_id", name="uq_finance_invoice_item_id_hospital"),
        ForeignKeyConstraint(
            ["invoice_id", "hospital_id"],
            ["finance_invoices.id", "finance_invoices.hospital_id"],
            name="fk_finance_invoice_item_invoice_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_finance_invoice_item_department_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["clinical_module_record_id", "hospital_id"],
            ["clinical_module_records.id", "clinical_module_records.hospital_id"],
            name="fk_finance_invoice_item_clinical_record_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("quantity > 0 AND unit_price_minor >= 0 AND line_total_minor >= 0", name="ck_finance_invoice_item_amounts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    invoice_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    department_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    clinical_module_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str] = mapped_column(String(240), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class FinancePayment(Base):
    __tablename__ = "finance_payments"
    __table_args__ = (
        UniqueConstraint("id", "hospital_id", name="uq_finance_payment_id_hospital"),
        UniqueConstraint("provider", "provider_reference", name="uq_finance_payment_provider_reference"),
        ForeignKeyConstraint(
            ["invoice_id", "hospital_id"],
            ["finance_invoices.id", "finance_invoices.hospital_id"],
            name="fk_finance_payment_invoice_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            ["patient_hospital_links.id", "patient_hospital_links.hospital_id"],
            name="fk_finance_payment_patient_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount_minor > 0", name="ck_finance_payment_amount_positive"),
        CheckConstraint("currency = 'NGN'", name="ck_finance_payment_currency_ngn"),
        CheckConstraint("status IN ('pending', 'succeeded', 'failed')", name="ck_finance_payment_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    invoice_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    patient_hospital_link_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(30), nullable=False)
    provider_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    external_reference: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    recorded_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class FinancePaymentAllocation(Base):
    __tablename__ = "finance_payment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["payment_id", "hospital_id"],
            ["finance_payments.id", "finance_payments.hospital_id"],
            name="fk_finance_payment_allocation_payment_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["invoice_item_id", "hospital_id"],
            ["finance_invoice_items.id", "finance_invoice_items.hospital_id"],
            name="fk_finance_payment_allocation_item_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_finance_payment_allocation_department_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount_minor > 0", name="ck_finance_payment_allocation_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    payment_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    invoice_item_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    department_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)


class FinanceExpense(Base):
    __tablename__ = "finance_expenses"
    __table_args__ = (
        UniqueConstraint("id", "hospital_id", name="uq_finance_expense_id_hospital"),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_finance_expense_department_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            ["patient_hospital_links.id", "patient_hospital_links.hospital_id"],
            name="fk_finance_expense_patient_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount_minor > 0", name="ck_finance_expense_amount_positive"),
        CheckConstraint("status IN ('submitted', 'approved', 'rejected', 'paid', 'void')", name="ck_finance_expense_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    department_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    patient_hospital_link_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    vendor: Mapped[str] = mapped_column(String(180), default="", nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="submitted", nullable=False)
    payment_reference: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    approved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    paid_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    incurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class FinanceJournalEntry(Base):
    __tablename__ = "finance_journal_entries"
    __table_args__ = (
        UniqueConstraint("hospital_id", "source_type", "source_id", "entry_type", name="uq_finance_journal_source_event"),
        UniqueConstraint("id", "hospital_id", name="uq_finance_journal_id_hospital"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    posted_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=utcnow, nullable=False)


class FinanceJournalLine(Base):
    __tablename__ = "finance_journal_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["journal_entry_id", "hospital_id"],
            ["finance_journal_entries.id", "finance_journal_entries.hospital_id"],
            name="fk_finance_journal_line_entry_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["account_id", "hospital_id"],
            ["finance_accounts.id", "finance_accounts.hospital_id"],
            name="fk_finance_journal_line_account_hospital",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_finance_journal_line_department_hospital",
            ondelete="RESTRICT",
        ),
        CheckConstraint("debit_minor >= 0 AND credit_minor >= 0", name="ck_finance_journal_line_nonnegative"),
        CheckConstraint("(debit_minor > 0 AND credit_minor = 0) OR (credit_minor > 0 AND debit_minor = 0)", name="ck_finance_journal_line_one_side"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True, nullable=False)
    journal_entry_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    account_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    department_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    debit_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    credit_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    memo: Mapped[str] = mapped_column(String(240), default="", nullable=False)
