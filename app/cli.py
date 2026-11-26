import argparse
import secrets
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database import engine, SessionLocal
from app.models import Hospital, HospitalMembership, User
from app.security import hash_password


VALID_HOSPITAL_ROLES = {
    "hospital_admin",
    "doctor",
    "staff",
    "referral_coordinator",
}


def verify_database_migrations() -> None:
    """Require the database to be upgraded to the current Alembic head."""

    project_root = Path(__file__).resolve().parent.parent
    alembic_ini = project_root / "alembic.ini"

    if not alembic_ini.is_file():
        raise SystemExit(
            "alembic.ini was not found. Run this command from the "
            "AleDoc backend project."
        )

    try:
        alembic_config = Config(str(alembic_ini))
        script = ScriptDirectory.from_config(alembic_config)
        expected_heads = set(script.get_heads())

        with engine.connect() as connection:
            migration_context = MigrationContext.configure(connection)
            current_heads = set(migration_context.get_current_heads())

        if not expected_heads or current_heads != expected_heads:
            raise SystemExit(
                "Database migrations are not at the current Alembic head.\n"
                "Run 'alembic upgrade head' and try again."
            )

    except SystemExit:
        raise

    except Exception as exc:
        raise SystemExit(
            "Could not verify the database migration status. "
            "Check your database configuration and Alembic setup."
        ) from exc


def normalize_email(value: str) -> str:
    try:
        return validate_email(
            value.strip(),
            check_deliverability=False,
        ).normalized.lower()

    except EmailNotValidError as exc:
        raise SystemExit(f"Invalid email address: {exc}") from exc


def clean_required_text(value: str, field_name: str, max_length: int) -> str:
    cleaned = " ".join(value.split())

    if not cleaned:
        raise SystemExit(f"{field_name} cannot be empty.")

    if len(cleaned) > max_length:
        raise SystemExit(
            f"{field_name} cannot exceed {max_length} characters."
        )

    return cleaned


def generate_patient_uid(db) -> str:
    while True:
        uid = "ALD-" + secrets.token_hex(6).upper()

        exists = db.scalar(
            select(User.id).where(User.patient_uid == uid)
        )

        if not exists:
            return uid


def create_unusable_initial_password_hash() -> str:
    """
    Store a hash of a random secret that is never displayed or returned.

    The staff member must replace it during email OTP activation.
    """
    random_secret = secrets.token_urlsafe(48)
    return hash_password(random_secret)


def create_hospital(args) -> None:
    verify_database_migrations()

    db = SessionLocal()

    try:
        hospital_name = clean_required_text(
            args.name,
            "Hospital name",
            180,
        )
        area = " ".join((args.area or "").split())

        if len(area) > 180:
            raise SystemExit("Hospital area cannot exceed 180 characters.")

        admin_name = clean_required_text(
            args.admin_name,
            "Administrator name",
            120,
        )
        email = normalize_email(args.admin_email)

        if db.scalar(select(User.id).where(User.email == email)):
            raise SystemExit(
                "An account with that email already exists."
            )

        hospital = Hospital(
            name=hospital_name,
            area=area,
            is_active=True,
        )

        db.add(hospital)
        db.flush()

        admin = User(
            patient_uid=generate_patient_uid(db),
            name=admin_name,
            email=email,
            password_hash=create_unusable_initial_password_hash(),
            role="hospital_staff",
            email_verified=False,
            is_active=True,
        )

        db.add(admin)
        db.flush()

        membership = HospitalMembership(
            user_id=admin.id,
            hospital_id=hospital.id,
            role="hospital_admin",
            is_active=True,
        )

        db.add(membership)
        db.commit()

        print("\nHospital and administrator account provisioned.")
        print(f"Hospital ID: {hospital.id}")
        print(f"Hospital: {hospital.name}")
        print(f"Administrator email: {email}")
        print(f"Administrator user ID: {admin.id}")
        print("Account status: Pending email activation")
        print(
            "The administrator must request an activation code "
            "and set a password before signing in."
        )

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


def add_hospital_member(args) -> None:
    if args.role not in VALID_HOSPITAL_ROLES:
        raise SystemExit(
            "Invalid hospital role. Choose one of: "
            + ", ".join(sorted(VALID_HOSPITAL_ROLES))
        )

    verify_database_migrations()

    db = SessionLocal()

    try:
        hospital = db.scalar(
            select(Hospital).where(
                Hospital.id == args.hospital_id,
                Hospital.is_active.is_(True),
            )
        )

        if hospital is None:
            raise SystemExit("Active hospital not found.")

        staff_name = clean_required_text(
            args.name,
            "Staff name",
            120,
        )
        email = normalize_email(args.email)

        if db.scalar(select(User.id).where(User.email == email)):
            raise SystemExit(
                "An account with this email already exists. "
                "Existing patient accounts cannot be converted "
                "into hospital staff accounts."
            )

        staff = User(
            patient_uid=generate_patient_uid(db),
            name=staff_name,
            email=email,
            password_hash=create_unusable_initial_password_hash(),
            role="hospital_staff",
            email_verified=False,
            is_active=True,
        )

        db.add(staff)
        db.flush()

        membership = HospitalMembership(
            user_id=staff.id,
            hospital_id=hospital.id,
            role=args.role,
            is_active=True,
        )

        db.add(membership)
        db.commit()

        print("\nHospital staff account provisioned.")
        print(f"Hospital ID: {hospital.id}")
        print(f"Hospital: {hospital.name}")
        print(f"Staff user ID: {staff.id}")
        print(f"Email: {staff.email}")
        print(f"Hospital role: {args.role}")
        print("Account status: Pending email activation")
        print(
            "The staff member must request an activation code "
            "and set a password before signing in."
        )

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(
        description="AleDoc operator provisioning commands"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    hospital_parser = subparsers.add_parser(
        "create-hospital",
        help="Create a hospital and its first administrator",
    )

    hospital_parser.add_argument("--name", required=True)
    hospital_parser.add_argument("--area", default="")
    hospital_parser.add_argument("--admin-name", required=True)
    hospital_parser.add_argument("--admin-email", required=True)
    hospital_parser.set_defaults(func=create_hospital)

    member_parser = subparsers.add_parser(
        "add-hospital-member",
        help="Create a new staff account for an existing hospital",
    )

    member_parser.add_argument(
        "--hospital-id",
        type=int,
        required=True,
    )
    member_parser.add_argument("--name", required=True)
    member_parser.add_argument("--email", required=True)
    member_parser.add_argument(
        "--role",
        choices=sorted(VALID_HOSPITAL_ROLES),
        required=True,
    )
    member_parser.set_defaults(func=add_hospital_member)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()