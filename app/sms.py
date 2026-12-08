import base64
import json
import urllib.parse
import urllib.request
from flask import current_app


def is_sms_configured() -> bool:
    provider = current_app.config.get("SMS_PROVIDER", "")
    if provider == "twilio":
        return all(
            [
                current_app.config.get("TWILIO_ACCOUNT_SID"),
                current_app.config.get("TWILIO_AUTH_TOKEN"),
                current_app.config.get("TWILIO_FROM_NUMBER"),
            ]
        )
    if provider == "webhook":
        return bool(current_app.config.get("SMS_WEBHOOK_URL"))
    return False


def send_otp_sms(mobile_digits: str, otp_code: str) -> tuple[bool, str]:
    """Send an OTP SMS via the configured provider. Never fakes delivery when unconfigured."""
    provider = current_app.config.get("SMS_PROVIDER", "")
    if not is_sms_configured():
        return False, "No SMS provider is configured."

    # Format E.164 best-effort if 10 digits without '+'
    to_number = f"+{mobile_digits}" if len(mobile_digits) > 10 else mobile_digits
    message_body = f"CLASS ARENA verification code: {otp_code}. Valid for 5 minutes."

    try:
        if provider == "twilio":
            sid = current_app.config["TWILIO_ACCOUNT_SID"]
            token = current_app.config["TWILIO_AUTH_TOKEN"]
            from_num = current_app.config["TWILIO_FROM_NUMBER"]
            url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
            payload = urllib.parse.urlencode(
                {"To": to_number, "From": from_num, "Body": message_body}
            ).encode("utf-8")
            auth_b64 = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Authorization": f"Basic {auth_b64}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    return True, "OTP sent via Twilio."
                return False, f"Twilio returned status {resp.status}."

        if provider == "webhook":
            url = current_app.config["SMS_WEBHOOK_URL"]
            payload = json.dumps(
                {"to": to_number, "message": message_body, "otp": otp_code}
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    return True, "OTP sent via SMS webhook."
                return False, f"SMS webhook returned status {resp.status}."

        return False, "Unsupported SMS provider."
    except Exception as exc:
        return False, f"SMS delivery failed: {exc}"
