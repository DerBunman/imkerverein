"""Keep reset-link tokens out of Django request and development-server messages."""
import logging
import re

RESET_PATH = re.compile(r"(/konto/passwort-zuruecksetzen/)[^\s/?]+/[^\s/?]+")


class RedactResetPath(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        redacted = RESET_PATH.sub(r"\1[redacted]/[redacted]", message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True
