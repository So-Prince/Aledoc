import smtplib
from email.message import EmailMessage
from app.config import settings


def send_email_otp(recipient: str, otp: str) -> None:
    subject = "Your AleDoc verification code"
    body = (
        f"Your AleDoc verification code is {otp}.\n\n"
        f"It expires in {settings.otp_expire_minutes} minutes. "
        "Do not share this code with anyone. AleDoc staff will never ask you to disclose it."
    )

    if settings.email_backend == "console":
        if settings.app_env == "production":
            raise RuntimeError("Console email backend is forbidden in production.")
        print(f"\n[DEVELOPMENT ONLY] AleDoc OTP for {recipient}: {otp}\n")
        return

    if not all([settings.smtp_host, settings.smtp_username, settings.smtp_password]):
        raise RuntimeError("SMTP_HOST, SMTP_USERNAME and SMTP_PASSWORD must be configured.")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message.set_content(body)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        if settings.smtp_use_tls:
            server.starttls()
        server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)
