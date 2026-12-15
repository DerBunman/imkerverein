from typing import ClassVar

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .permissions import PermissionCode


class UserManager(BaseUserManager):
    use_in_migrations = True

    @classmethod
    def normalize_email(cls, email):
        return super().normalize_email(email).strip().lower()

    def get_by_natural_key(self, username):
        return self.get(email__iexact=self.normalize_email(username))

    async def aget_by_natural_key(self, username):
        return await self.aget(email__iexact=self.normalize_email(username))

    def _create_user(self, email, password, **extra_fields):
        if not email or not email.strip():
            raise ValueError("An email address is required.")
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        if extra_fields["is_staff"] or extra_fields["is_superuser"]:
            raise ValueError("Use the explicit superuser creation path for privileged accounts.")
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields["is_staff"] is not True or extra_fields["is_superuser"] is not True:
            raise ValueError("A superuser must be staff and superuser.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Authentication account only. Club membership is a separate domain entity."""

    username = None
    email = models.EmailField("email address", unique=True)
    completed_login_at = models.DateTimeField(null=True, blank=True, editable=False)
    mfa_epoch = models.PositiveBigIntegerField(default=0, editable=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects = UserManager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
            models.CheckConstraint(
                condition=~models.Q(email=""), name="accounts_user_email_not_empty"
            ),
        ]

    def _get_session_auth_hash(self, secret=None):
        # Preserve pre-MFA sessions for the zero epoch. Replacing a factor,
        # using a recovery code or revoking sessions rotates the epoch.
        if self.mfa_epoch == 0:
            return super()._get_session_auth_hash(secret=secret)
        return salted_hmac(
            "django.contrib.auth.models.AbstractBaseUser.get_session_auth_hash",
            f"{self.password}:{self.mfa_epoch}",
            secret=secret,
            algorithm="sha256",
        ).hexdigest()

    def clean(self):
        super().clean()
        self.email = self.__class__.objects.normalize_email(self.email)

    def save(self, *args, **kwargs):
        self.email = self.__class__.objects.normalize_email(self.email)
        return super().save(*args, **kwargs)


class Role(models.Model):
    """Editable club role; neither its name nor a club office grants access."""

    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    office_hint = models.CharField(max_length=120, blank=True)
    template_key = models.CharField(max_length=32, unique=True, null=True, blank=True, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="accounts_role_name_ci_unique"),
            models.CheckConstraint(condition=~models.Q(name=""), name="accounts_role_name_not_empty"),
            models.CheckConstraint(
                condition=models.Q(archived_at__isnull=True) | models.Q(is_active=False),
                name="accounts_archived_role_inactive",
            ),
        ]

    def __str__(self):
        return self.name


class RolePermission(models.Model):
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="permissions")
    permission = models.CharField(max_length=64, choices=PermissionCode.choices)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["role", "permission"], name="accounts_role_permission_unique"),
            models.CheckConstraint(
                condition=models.Q(permission__in=PermissionCode.values),
                name="accounts_role_permission_known",
            ),
        ]


class ScopedGrant(models.Model):
    """A global capability or a resource-scoped grant; never an object-policy bypass."""

    scope_resource = models.CharField(max_length=64, blank=True, default="")
    scope_id = models.CharField(max_length=128, blank=True, default="")
    valid_from = models.DateTimeField(default=timezone.now)
    valid_until = models.DateTimeField(blank=True, null=True)
    revoked_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(
                    models.Q(scope_resource="", scope_id="")
                    | (~models.Q(scope_resource="") & ~models.Q(scope_id=""))
                ),
                name="%(app_label)s_%(class)s_scope_pair",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_until__isnull=True)
                | models.Q(valid_until__gt=models.F("valid_from")),
                name="%(app_label)s_%(class)s_valid_interval",
            ),
        ]


class RoleAssignment(ScopedGrant):
    automatic_member_role = models.BooleanField(default=False, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="club_roles")
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="assignments")

    class Meta(ScopedGrant.Meta):
        pass


class DirectPermissionGrant(ScopedGrant):
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="club_direct_grants")
    permission = models.CharField(max_length=64, choices=PermissionCode.choices)

    class Meta(ScopedGrant.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            *ScopedGrant.Meta.constraints,
            models.CheckConstraint(
                condition=models.Q(permission__in=PermissionCode.values),
                name="accounts_direct_permission_known",
            ),
        ]


class AuthRateBucket(models.Model):
    """Bounded, pseudonymous fixed-window authentication attempt counter."""

    action = models.CharField(max_length=16)
    key = models.CharField(max_length=64)
    window_start = models.PositiveBigIntegerField()
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["action", "key"], name="accounts_auth_bucket_unique"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["action", "window_start"], name="accounts_auth_window_idx"),
        ]


class MFADevice(models.Model):
    """One active TOTP device per account; never expose encrypted_seed in UI."""

    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="mfa_device")
    encrypted_seed = models.TextField(editable=False)
    last_timecode = models.BigIntegerField(default=-1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)


class MFARecoveryCode(models.Model):
    device = models.ForeignKey(MFADevice, on_delete=models.PROTECT, related_name="recovery_codes")
    digest = models.CharField(max_length=64, unique=True, editable=False)
    used_at = models.DateTimeField(blank=True, null=True, editable=False)


class Invitation(models.Model):
    """Single-use email-bound account invitation; never stores the bearer token."""

    email = models.EmailField()
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.OneToOneField(
        User, on_delete=models.PROTECT, null=True, blank=True,
        related_name="accepted_invitation",
    )

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                Lower("email"), condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True),
                name="accounts_invite_one_open_email",
            ),
            models.CheckConstraint(
                condition=models.Q(email=Lower("email")) & ~models.Q(email=""),
                name="accounts_invite_normalized_email",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("created_at")),
                name="accounts_invite_valid_interval",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(accepted_at__isnull=True, accepted_user__isnull=True)
                    | models.Q(
                        accepted_at__isnull=False, accepted_user__isnull=False,
                        revoked_at__isnull=True, accepted_at__gte=models.F("created_at"),
                        accepted_at__lt=models.F("expires_at"),
                    )
                ),
                name="accounts_invite_acceptance_pair",
            ),
        ]


class RoleControl(models.Model):
    """Singleton row serializes all role administration mutations."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    initialized = models.BooleanField(default=False)
    member_base_role = models.ForeignKey(Role, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(id=1), name="accounts_role_control_singleton"),
        ]


class RoleAdministration(models.Model):
    """Explicit administrative authority, independent of club office or staff."""

    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="role_administration")
    recovery = models.BooleanField(default=False)
    can_manage = models.BooleanField(default=False)
    can_assign = models.BooleanField(default=False)
    delegable_codes = models.JSONField(default=list)
    revoked_at = models.DateTimeField(null=True, blank=True)


class RoleAuditEvent(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="role_audit_events")
    action = models.CharField(max_length=48)
    target_user = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="role_audit_targets",
    )
    role = models.ForeignKey(Role, on_delete=models.PROTECT, null=True, blank=True)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
