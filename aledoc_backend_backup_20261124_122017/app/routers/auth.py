import secrets
from datetime import timedelta
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select, desc
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.email_service import send_email_otp
from app.models import User, EmailOTP, SessionToken
from app.schemas import RegisterRequest, VerifyEmailRequest, LoginRequest, AuthResponse, UserResponse
from app.security import (
    create_otp, hash_otp, hash_password, verify_password,
    create_session_token, hash_session_token, session_expiry, utcnow
)

router = APIRouter(prefix="/api", tags=["authentication"])


def issue_session(db: Session, user: User) -> str:
    raw_token = create_session_token()
    db.add(SessionToken(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        expires_at=session_expiry(),
    ))
    return raw_token


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    latest = db.scalar(
        select(EmailOTP).where(
            EmailOTP.email == email,
            EmailOTP.purpose == "registration",
            EmailOTP.consumed_at.is_(None),
        ).order_by(desc(EmailOTP.created_at))
    )
    if latest and utcnow() - latest.created_at < timedelta(seconds=settings.otp_resend_seconds):
        raise HTTPException(status_code=429, detail="Please wait before requesting another code.")

    otp = create_otp()
    challenge = EmailOTP(
        email=email,
        purpose="registration",
        name=payload.name,
        password_hash=hash_password(payload.password),
        otp_hash=hash_otp(email, otp),
        expires_at=utcnow() + timedelta(minutes=settings.otp_expire_minutes),
    )
    db.add(challenge)
    db.commit()
    try:
        send_email_otp(email, otp)
    except Exception:
        db.delete(challenge)
        db.commit()
        raise HTTPException(status_code=503, detail="Email delivery is unavailable. Please try again later.")
    return {"message": "Verification code sent. Check your email.", "expires_in_seconds": settings.otp_expire_minutes * 60}


@router.post("/verify-email", response_model=AuthResponse)
def verify_email(payload: VerifyEmailRequest, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    challenge = db.scalar(
        select(EmailOTP).where(
            EmailOTP.email == email,
            EmailOTP.purpose == "registration",
            EmailOTP.consumed_at.is_(None),
        ).order_by(desc(EmailOTP.created_at))
    )
    if not challenge:
        raise HTTPException(status_code=400, detail="No active verification request. Register again.")
    if challenge.expires_at <= utcnow():
        raise HTTPException(status_code=400, detail="Verification code expired. Register again.")
    if challenge.attempts >= settings.otp_max_attempts:
        raise HTTPException(status_code=429, detail="Too many incorrect attempts. Register again.")
    challenge.attempts += 1
    if not secrets.compare_digest(challenge.otp_hash, hash_otp(email, payload.otp)):
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid verification code.")

    if db.scalar(select(User.id).where(User.email == email)):
        challenge.consumed_at = utcnow()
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
    challenge.consumed_at = utcnow()
    db.add(user)
    db.flush()
    token = issue_session(db, user)
    db.commit()
    db.refresh(user)
    return AuthResponse(access_token=token, user=UserResponse.model_validate(user))


def get_current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    scheme, _, raw_token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    token_hash = hash_session_token(raw_token)
    session = db.scalar(select(SessionToken).where(SessionToken.token_hash == token_hash))
    if not session or session.revoked_at is not None or session.expires_at <= utcnow():
        raise HTTPException(status_code=401, detail="Session expired or revoked. Please sign in again.")
    user = db.get(User, session.user_id)
    if not user or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=401, detail="Account is unavailable.")
    return user


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Account is not active or verified.")
    token = issue_session(db, user)
    db.commit()
    return AuthResponse(access_token=token, user=UserResponse.model_validate(user))


@router.post("/logout")
def logout(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
):
    scheme, _, raw_token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    session = db.scalar(select(SessionToken).where(SessionToken.token_hash == hash_session_token(raw_token)))
    if not session or session.revoked_at is not None:
        raise HTTPException(status_code=401, detail="Session is not active.")
    session.revoked_at = utcnow()
    db.commit()
    return {"message": "Signed out successfully."}


@router.get("/me", response_model=UserResponse)
def get_me(user: User = Depends(get_current_user)):
    return user
