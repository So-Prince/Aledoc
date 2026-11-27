import smtplib
import ssl
from email.message import EmailMessage

from app.config import settings


def send_email_otp(recipient: str, otp: str, purpose: str = "verification") -> None:
    if purpose == "password_reset":
        subject = "Reset your AleDoc password"
        intro = "Your AleDoc password-reset code is"

    elif purpose == "staff_activation":
        subject = "Activate your AleDoc hospital staff account"
        intro = "Your AleDoc hospital staff activation code is"

    else:
        subject = "Your AleDoc verification code"
        intro = "Your AleDoc verification code is"

    body = (
        f"{intro} {otp}.\n\n"
        f"It expires in {settings.otp_expire_minutes} minutes. "
        "Do not share this code with anyone. "
        "AleDoc staff will never ask you to disclose it."
    )

    if settings.email_backend == "console":
        if settings.app_env == "production":
            raise RuntimeError(
                "Console email backend is forbidden in production."
            )

        print(
            f"\n[DEVELOPMENT ONLY] AleDoc {purpose} OTP "
            f"for {recipient}: {otp}\n"
        )
        return

    if not all([
        settings.smtp_host,
        settings.smtp_username,
        settings.smtp_password,
        settings.smtp_from,
    ]):
        raise RuntimeError(
            "SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM "
            "must be configured."
        )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message.set_content(body)

    context = ssl.create_default_context()

    with smtplib.SMTP(
        settings.smtp_host,
        settings.smtp_port,
        timeout=15,
    ) as server:
        server.ehlo()

        if settings.smtp_use_tls:
            server.starttls(context=context)
            server.ehlo()

        server.login(
            settings.smtp_username,
            settings.smtp_password,
        )

        server.send_message(message)