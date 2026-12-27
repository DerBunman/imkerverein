"""Keep token paths and search/feed queries out of Django request messages."""
import logging
import re

RESET_PATH = re.compile(r"(/konto/passwort-zuruecksetzen/)[^\s/?]+/[^\s/?]+")


INVITATION_PATH = re.compile(r"(/konto/einladung/link/)[^\s/?]+")
EMAIL_CHANGE_PATH = re.compile(r"(/konto/email-aendern/link/)[^\s/?]+")
APPLICATION_PATH = re.compile(r"(/mitglied-werden/link/)[^\s/?]+")
EVENT_SEARCH = re.compile(r"((?:/verwaltung/termine/[0-9a-fA-F-]+/|/termine/))\?[^\s\"']+")
PORTAL_SEARCH = re.compile(r"(/konto/suche/?)\?[^\s\"']+")
CALENDAR_FEED = re.compile(r"(/termine/abo/)[^\s\"']+")


class RedactResetPath(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        redacted = RESET_PATH.sub(r"\1[redacted]/[redacted]", message)
        redacted = INVITATION_PATH.sub(r"\1[redacted]", redacted)
        redacted = EMAIL_CHANGE_PATH.sub(r"\1[redacted]", redacted)
        redacted = APPLICATION_PATH.sub(r"\1[redacted]", redacted)
        redacted = EVENT_SEARCH.sub(r"\1?[redacted]", redacted)
        redacted = PORTAL_SEARCH.sub(r"\1?[redacted]", redacted)
        redacted = CALENDAR_FEED.sub(r"\1[redacted]", redacted)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True
