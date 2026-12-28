"""Bounded limits and signing domains for association membership reports (#96)."""

MAX_MEMBERS = 250
MAX_HISTORY_ROWS = 5000
SNAPSHOT_DIGEST_VERSION = 2
LEGACY_ATTESTATION_TOKEN_AGE = 30 * 60
LEGACY_ATTESTATION_SALT = "fees.legacy-membership-report-attestation.v1"
LEGACY_REVIEW_SALT = "fees.legacy-membership-report-review.v1"
MAX_LEGACY_REVIEW_BYTES = 2 * 1024 * 1024
