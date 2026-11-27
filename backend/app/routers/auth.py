import secrets
import logging
from datetime import timedelta
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import desc, select, delete, update
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.email_service import send_email_otp
from app.permissions import write_audit
from app.models import User, EmailOTP, SessionToken, AuthRateLimit
from app.schemas import (
    RegisterRequest,
    VerifyEmailRequest,
    LoginRequest,
    AuthResponse,
    UserResponse,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    StaffActivationRequest,
    StaffActivationVerifyRequest,
)
from app.security import (
    create_otp, hash_otp, hash_password, verify_password,
    create_session_token, hash_session_token, hash_rate_limit_key,
    session_expiry, utcnow,
)

router = APIRouter(prefix="/api", tags=["authentication"])
logger = logging.getLogger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)

def _client_ip(request: Request) -> str:
    # Do not trust X-Forwarded-For unless your reverse proxy is explicitly configured.
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(db: Session, *, action: str, email: str, ip: str,
                       max_attempts: int, window_seconds: int, block_seconds: int) -> None:
    """Persistent throttle for each action/email/client-IP combination; keys are hashed."""
    now = utcnow()
    key = hash_rate_limit_key(f"{action}:{email.lower()}:{ip}")
    bucket = db.scalar(select(AuthRateLimit).where(AuthRateLimit.bucket_key == key))
    if bucket and bucket.blocked_until and bucket.blocked_until > now:
        raise HTTPException(status_code=429, detail="Too many attempts. Please try again later.")

    if not bucket:
        bucket = AuthRateLimit(bucket_key=key, attempts=0, window_started_at=now)
        db.add(bucket)
        db.flush()
    elif (now - bucket.window_started_at).total_seconds() >= window_seconds:
        bucket.attempts = 0
        bucket.window_started_at = now
        bucket.blocked_until = None

    if bucket.attempts >= max_attempts:
        bucket.blocked_until = now + timedelta(seconds=block_seconds)
        db.commit()
        raise HTTPException(status_code=429, detail="Too many attempts. Please try again later.")

    bucket.attempts += 1
    if bucket.attempts >= max_attempts:
        bucket.blocked_until = now + timedelta(seconds=block_seconds)
    db.commit()


def clear_login_limits(db: Session, email: str, ip: str) -> None:
    key = hash_rate_limit_key(f"login:{email.lower()}:{ip}")
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.bucket_key == key))
    db.commit()


def issue_session(db: Session, user: User) -> str:
    raw_token = create_session_token()
    db.add(SessionToken(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        expires_at=session_expiry(),
    ))
    return raw_token


def latest_challenge(db: Session, email: str, purpose: str) -> EmailOTP | None:
    return db.scalar(
        select(EmailOTP).where(
            EmailOTP.email == email,
            EmailOTP.purpose == purpose,
            EmailOTP.consumed_at.is_(None),
        ).order_by(desc(EmailOTP.created_at), desc(EmailOTP.id))
    )

def consume_challenge(db: Session, challenge: EmailOTP) -> None:
    """
    Atomically consume an OTP.

    Only one request can successfully change an active OTP
    from unconsumed to consumed.
    """
    now = utcnow()

    result = db.execute(
        update(EmailOTP)
        .where(
            EmailOTP.id == challenge.id,
            EmailOTP.consumed_at.is_(None),
            EmailOTP.expires_at > now,
        )
        .values(consumed_at=now)
    )

    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This verification code is no longer valid or has already been used.",
        )
    
def create_challenge(db: Session, *, email: str, purpose: str, name: str,
                     password_hash_value: str) -> tuple[EmailOTP, str]:
    now = utcnow()
    previous = latest_challenge(db, email, purpose)
    if previous:
        if (now - previous.created_at).total_seconds() < settings.otp_resend_seconds:
            raise HTTPException(status_code=429, detail="Please wait before requesting another code.")
        previous.consumed_at = now

    otp = create_otp()
    challenge = EmailOTP(
        email=email,
        purpose=purpose,
        name=name,
        password_hash=password_hash_value,
        otp_hash=hash_otp(email, otp),
        attempts=0,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.otp_expire_minutes),
    )
    db.add(challenge)
    db.commit()
    return challenge, otp


def verify_challenge(
    db: Session,
    *,
    email: str,
    purpose: str,
    otp: str,
) -> EmailOTP:
    challenge = latest_challenge(db, email, purpose)

    if not challenge:
        raise HTTPException(
            status_code=400,
            detail="No active code request. Request a new code.",
        )

    now = utcnow()

    if challenge.expires_at <= now:
        db.execute(
            update(EmailOTP)
            .where(
                EmailOTP.id == challenge.id,
                EmailOTP.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        db.commit()

        raise HTTPException(
            status_code=400,
            detail="The code has expired. Request a new code.",
        )

    # Reserve one verification attempt atomically.
    # Concurrent requests cannot exceed the configured attempt limit.
    result = db.execute(
        update(EmailOTP)
        .where(
            EmailOTP.id == challenge.id,
            EmailOTP.consumed_at.is_(None),
            EmailOTP.expires_at > now,
            EmailOTP.attempts < settings.otp_max_attempts,
        )
        .values(attempts=EmailOTP.attempts + 1)
    )

    if result.rowcount != 1:
        db.rollback()

        current = db.get(EmailOTP, challenge.id)

        if not current or current.consumed_at is not None:
            raise HTTPException(
                status_code=400,
                detail="No active code request. Request a new code.",
            )

        now = utcnow()

        if current.expires_at <= now:
            db.execute(
                update(EmailOTP)
                .where(
                    EmailOTP.id == current.id,
                    EmailOTP.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            db.commit()

            raise HTTPException(
                status_code=400,
                detail="The code has expired. Request a new code.",
            )

        if current.attempts >= settings.otp_max_attempts:
            db.execute(
                update(EmailOTP)
                .where(
                    EmailOTP.id == current.id,
                    EmailOTP.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            db.commit()

            raise HTTPException(
                status_code=429,
                detail="Too many incorrect attempts. Request a new code.",
            )

        raise HTTPException(
            status_code=409,
            detail="The verification request could not be completed. Try again.",
        )

    # Persist the attempt before checking the submitted code.
    db.commit()
    db.refresh(challenge)

    valid = secrets.compare_digest(
        challenge.otp_hash,
        hash_otp(email, otp),
    )

    if not valid:
        if challenge.attempts >= settings.otp_max_attempts:
            db.execute(
                update(EmailOTP)
                .where(
                    EmailOTP.id == challenge.id,
                    EmailOTP.consumed_at.is_(None),
                )
                .values(consumed_at=utcnow())
            )

        db.commit()

        raise HTTPException(
            status_code=400,
            detail="Invalid verification code.",
        )

    return challenge


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    enforce_rate_limit(
        db, action="register", email=email, ip=_client_ip(request),
        max_attempts=settings.auth_request_max_attempts,
        window_seconds=settings.auth_request_window_minutes * 60,
        block_seconds=settings.auth_request_window_minutes * 60,
    )
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    challenge, otp = create_challenge(
        db, email=email, purpose="registration", name=payload.name,
        password_hash_value=hash_password(payload.password),
    )
    try:
        send_email_otp(email, otp, "verification")
    except Exception:
        db.delete(challenge)
        db.commit()
        raise HTTPException(status_code=503, detail="Email delivery is unavailable. Please try again later.")
    return {"message": "Verification code sent. Check your email.", "expires_in_seconds": settings.otp_expire_minutes * 60}


@router.post("/verify-email", response_model=AuthResponse)
def verify_email(payload: VerifyEmailRequest, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    challenge = verify_challenge(db, email=email, purpose="registration", otp=payload.otp)

    if db.scalar(select(User.id).where(User.email == email)):
        # challenge.consumed_at = utcnow()
        consume_challenge(db, challenge)
        db.commit()
        
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    
    uid = "ALD-" + secrets.token_hex(6).upper()
    while db.scalar(select(User.id).where(User.patient_uid == uid)):
        uid = "ALD-" + secrets.token_hex(6).upper()

    user = User(
        patient_uid=uid,
        name=challenge.name,
        email=email,
        password_hash=challenge.password_hash,
        role="patient",
        email_verified=True,
    )
    consume_challenge(db, challenge)
    db.add(user)
    db.flush()

    token = issue_session(db, user)

    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="email_verified",
    resource_type="user",
    resource_id=user.id,
)

    db.commit()
    db.refresh(user)
    return AuthResponse(access_token=token, user=UserResponse.model_validate(user))

@router.post(
    "/staff/activation/request",
    status_code=status.HTTP_202_ACCEPTED,
)
def request_staff_activation(
    payload: StaffActivationRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    email = str(payload.email).lower()

    enforce_rate_limit(
        db,
        action="staff_activation",
        email=email,
        ip=_client_ip(request),
        max_attempts=settings.auth_request_max_attempts,
        window_seconds=settings.auth_request_window_minutes * 60,
        block_seconds=settings.auth_request_window_minutes * 60,
    )

    generic = {
        "message": (
            "If an eligible hospital staff account exists, "
            "an activation code will be sent."
        )
    }

    user = db.scalar(
        select(User).where(
            User.email == email,
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(False),
        )
    )

    if not user:
        return generic

    try:
        challenge, otp = create_challenge(
            db,
            email=email,
            purpose="staff_activation",
            name=user.name,
            password_hash_value=user.password_hash,
        )

        send_email_otp(
            email,
            otp,
            "staff_activation",
        )

    except HTTPException as exc:
        if exc.status_code == 429:
            return generic
        raise

    except Exception:
        logger.exception(
            "Staff activation request failed for user ID %s",
            user.id,
        )

        if "challenge" in locals():
            db.delete(challenge)
            db.commit()

        # Do not reveal account or email-delivery status.
        return generic


@router.post("/staff/activation/verify")
def verify_staff_activation(
    payload: StaffActivationVerifyRequest,
    db: Session = Depends(get_db),
):
    email = str(payload.email).lower()

    challenge = verify_challenge(
        db,
        email=email,
        purpose="staff_activation",
        otp=payload.otp,
    )

    user = db.scalar(
        select(User).where(
            User.email == email,
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(False),
        )
    )

    if not user:
        consume_challenge(db, challenge)
        db.commit()

        raise HTTPException(
        status_code=400,
        detail="Staff activation request is no longer valid.",
    )

    consume_challenge(db, challenge)

    # if consumed.rowcount != 1:
    #     db.rollback()

    #     raise HTTPException(
    #         status_code=409,
    #         detail="This activation code has already been used.",
    #     )

    user.password_hash = hash_password(payload.new_password)
    user.email_verified = True

    # Revoke any sessions associated with this account.
    db.execute(
        update(SessionToken)
        .where(
            SessionToken.user_id == user.id,
            SessionToken.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )

    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="staff_activated",
    resource_type="user",
    resource_id=user.id,
)

    db.commit()

    return {
        "message": (
            "Hospital staff account activated successfully. "
            "You can now sign in using your email and new password."
        )
    }

def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required."
        )

    raw_token = credentials.credentials

    session = db.scalar(
        select(SessionToken).where(
            SessionToken.token_hash == hash_session_token(raw_token)
        )
    )

    if (
        not session
        or session.revoked_at is not None
        or session.expires_at <= utcnow()
    ):
        raise HTTPException(
            status_code=401,
            detail="Session expired or revoked. Please sign in again."
        )

    user = db.get(User, session.user_id)

    if not user or not user.is_active or not user.email_verified:
        raise HTTPException(
            status_code=401,
            detail="Account is unavailable."
        )

    return user


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    ip = _client_ip(request)
    enforce_rate_limit(
        db, action="login", email=email, ip=ip,
        max_attempts=settings.login_max_attempts,
        window_seconds=settings.login_window_minutes * 60,
        block_seconds=settings.login_block_minutes * 60,
    )
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Account is not active or verified.")
    clear_login_limits(db, email, ip)
    token = issue_session(db, user)
    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="login_success",
    resource_type="user",
    resource_id=user.id,
    )
    db.commit()
    return AuthResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    token_hash = hash_session_token(credentials.credentials)

    result = db.execute(
        update(SessionToken)
        .where(
            SessionToken.token_hash == token_hash,
            SessionToken.user_id == user.id,
            SessionToken.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )

    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=401,
            detail="Session is not active.",
        )
    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="logout_success",
    resource_type="user",
    resource_id=user.id,
    )
    db.commit()

    return {"message": "Signed out successfully."}


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    enforce_rate_limit(
        db, action="password_reset", email=email, ip=_client_ip(request),
        max_attempts=settings.auth_request_max_attempts,
        window_seconds=settings.auth_request_window_minutes * 60,
        block_seconds=settings.auth_request_window_minutes * 60,
    )
    # Same response whether the account exists or not, to reduce account enumeration.
    generic = {"message": "If an eligible account exists, a password-reset code will be sent."}
    user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True), User.email_verified.is_(True)))
    if not user:
        return generic
    try:
        challenge, otp = create_challenge(
            db, email=email, purpose="password_reset", name=user.name,
            password_hash_value=user.password_hash,
        )
        send_email_otp(email, otp, "password_reset")
    except HTTPException as exc:
        if exc.status_code == 429:
            return generic
        raise
    except Exception:
        if "challenge" in locals():
            db.delete(challenge)
            db.commit()
        # Do not reveal delivery or account state to the caller.
        return generic
    return {**generic, "expires_in_seconds": settings.otp_expire_minutes * 60}


@router.post("/password/reset")
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    challenge = verify_challenge(db, email=email, purpose="password_reset", otp=payload.otp)
    user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True), User.email_verified.is_(True)))
    if not user:
        consume_challenge(db, challenge)
        db.commit()

        raise HTTPException(
        status_code=400,
        detail="Password reset request is no longer valid.",
    )

    consume_challenge(db, challenge)

    user.password_hash = hash_password(payload.new_password)

    db.execute(
        SessionToken.__table__.update()
        .where(SessionToken.user_id == user.id, SessionToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="password_reset",
    resource_type="user",
    resource_id=user.id,
    )
    db.commit()
    return {"message": "Password reset successfully. Sign in again on your devices."}


@router.get("/sessions")
def list_sessions(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    current_hash = hash_session_token(credentials.credentials)

    sessions = db.scalars(
        select(SessionToken)
        .where(SessionToken.user_id == user.id)
        .order_by(desc(SessionToken.created_at))
    ).all()

    now = utcnow()

    return {
        "sessions": [
            {
                "id": item.id,
                "created_at": item.created_at.isoformat() + "Z",
                "expires_at": item.expires_at.isoformat() + "Z",
                "is_current": item.token_hash == current_hash,
                "is_active": (
                    item.revoked_at is None
                    and item.expires_at > now
                ),
                "revoked_at": (
                    item.revoked_at.isoformat() + "Z"
                    if item.revoked_at
                    else None
                ),
            }
            for item in sessions
        ]
    }



@router.delete("/sessions/{session_id}")
def revoke_session(session_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    session = db.scalar(select(SessionToken).where(SessionToken.id == session_id, SessionToken.user_id == user.id))
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    if session.revoked_at is None:
        session.revoked_at = utcnow()
        write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=None,
        action="session_revoked",
        resource_type="session",
        resource_id=session.id,
        )
        db.commit()
    return {"message": "Session revoked."}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    current_hash = hash_session_token(credentials.credentials)

    db.execute(
        update(SessionToken)
        .where(
            SessionToken.user_id == user.id,
            SessionToken.token_hash != current_hash,
            SessionToken.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
        )
    
    write_audit(
    db,
    actor_user_id=user.id,
    hospital_id=None,
    action="sessions_revoked_others",
    resource_type="user",
    resource_id=user.id,
    )

    db.commit()

    return {"message": "Other active sessions have been revoked."}

@router.get("/me", response_model=UserResponse)
def get_me(user: User = Depends(get_current_user)):
    return user
