"""Bind reset tokens to the same revocation epoch as login sessions."""
from django.contrib.auth.tokens import PasswordResetTokenGenerator


class ClubResetTokenGenerator(PasswordResetTokenGenerator):
    def _make_hash_value(self, user, timestamp):
        value = super()._make_hash_value(user, timestamp)
        # Keep existing valid zero-epoch tokens compatible.
        return f"{value}:{user.mfa_epoch}" if user.mfa_epoch else value


token_generator = ClubResetTokenGenerator()
