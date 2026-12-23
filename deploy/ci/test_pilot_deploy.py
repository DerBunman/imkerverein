"""Static policy checks for the owner-approved pilot VPS deployment path."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "compose.pilot.yaml"
CADDY = ROOT / "deploy/pilot/Caddyfile"
WORKFLOW = ROOT / ".github/workflows/deploy-pilot.yml"
INSTALL = ROOT / "docs/INSTALLATION.md"
ADMIN = ROOT / "docs/ADMINISTRATION.md"


class PilotVpsDeploymentTests(unittest.TestCase):
    def test_compose_pilot_supports_local_and_vps_without_mutable_images(self):
        text = COMPOSE.read_text(encoding="utf-8")
        for required in (
            "image: ${APP_IMAGE:-imkerverein-app:pilot}",
            "image: ${POSTGRES_IMAGE:-imkerverein-postgres:pilot}",
            "image: ${CADDY_IMAGE:-imkerverein-caddy:pilot}",
            "shared_buffers=128MB",
            "max_connections=20",
            "work_mem=4MB",
            "DJANGO_ALLOWED_HOSTS: ${DOMAIN:-localhost},localhost",
            "${CADDY_BIND_IP:-127.0.0.1}:80:80",
            "${CADDY_BIND_IP:-127.0.0.1}:443:443",
            "./${CADDYFILE:-deploy/caddy/Caddyfile}:/etc/caddy/Caddyfile:ro",
            "${MAILPIT_BIND_IP:-127.0.0.1}:${MAILPIT_UI_PORT:-8026}:8025",
            'MP_WEBROOT: "${MAILPIT_WEBROOT:-/}"',
            'MP_ALLOWED_HOSTS: "${MAILPIT_ALLOWED_HOSTS:-}"',
            "MAILPIT_USER: ${MAILPIT_USER:-imkerverein}",
            "MAILPIT_PASSWORD_HASH: ${MAILPIT_PASSWORD_HASH:-}",
            "mem_limit: 384m",
            'max-size: "10m"',
            'max-file: "3"',
        ):
            self.assertIn(required, text)
        self.assertIn("networks: [frontend, mailnet]", text)
        self.assertIn("MAILPIT_UI_PORT", text)

    def test_pilot_caddyfile_proxies_mailpit_with_basic_auth_and_redaction(self):
        text = CADDY.read_text(encoding="utf-8")
        for required in (
            "{$DOMAIN}",
            "handle /mail {",
            "route {",
            "redir * /mail/ 308",
            "handle /mail/* {",
            "basic_auth {",
            "{env.MAILPIT_USER} {env.MAILPIT_PASSWORD_HASH}",
            "reverse_proxy mailpit:8025",
            "reverse_proxy app:8000",
            "request_body {",
            "max_size 5MB",
            "format filter",
            'request>uri regexp "\\?.*$" "?[redacted]"',
            "wrap json",
        ):
            self.assertIn(required, text)
        self.assertNotIn("auto_https off", text)
        self.assertEqual(text.count("reverse_proxy "), 2)

    def test_deploy_workflow_is_main_only_immutable_and_uses_known_hosts(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for required in (
            "push:\n    branches: [main]",
            "workflow_dispatch:",
            "uses: ./.github/workflows/infrastructure.yml",
            "packages: write",
            "packages: read",
            "version=\"sha-$GITHUB_SHA\"",
            "docker buildx imagetools create",
            "docker buildx imagetools inspect --raw",
            "digest=\"sha256:$(sha256sum \"$manifest_file\" | awk '{print $1}')\"",
            "APP_IMAGE: ${{ needs.publish.outputs.app_image }}",
            "POSTGRES_IMAGE: ${{ needs.publish.outputs.postgres_image }}",
            "CADDY_IMAGE: ${{ needs.publish.outputs.caddy_image }}",
            "VPS_HOST: ${{ secrets.VPS_HOST }}",
            "VPS_USER: ${{ secrets.VPS_USER }}",
            "VPS_SSH_KEY: ${{ secrets.VPS_SSH_KEY }}",
            "VPS_KNOWN_HOSTS: ${{ secrets.VPS_KNOWN_HOSTS }}",
            "StrictHostKeyChecking=yes",
            "IdentitiesOnly=yes",
            "UserKnownHostsFile=",
            "GlobalKnownHostsFile=/dev/null",
            "ssh-keygen -F \"$VPS_HOST\"",
            "docker login ghcr.io -u '$GITHUB_ACTOR' --password-stdin",
            "compose.pilot.yaml",
            "deploy/pilot/Caddyfile",
            "compose pull",
            "compose ps -q worker app",
            "compose stop worker app",
            "compose up -d --wait db",
            "compose run --rm --no-deps -T app python src/manage.py migrate --noinput",
            "compose up -d --remove-orphans --wait",
            "compose up -d --force-recreate --no-deps caddy",
            "https://$VPS_HOST/healthz/",
            "https://$VPS_HOST/readyz/",
            "https://$VPS_HOST/mail/",
            "[ \"$mail_code\" != \"401\" ]",
        ):
            self.assertIn(required, text)
        self.assertNotIn(":latest", text)
        self.assertNotIn("StrictHostKeyChecking=no", text)
        self.assertNotIn("pull_request:", text)
        self.assertNotIn("set -x", text)
        self.assertIn("[ \"$VPS_USER\" = \"root\" ]", text)
        self.assertIn("Refusing root deployment", text)
        self.assertIn("Refusing non-digest-pinned image reference", text)
        self.assertIn("docker logout ghcr.io", text)
        self.assertIn("retry docker push", text)
        # Secrets must only be exposed to the deploy step, not checkout.
        deploy_step = text.split("      - name: Deploy pilot over SSH and verify HTTPS\n", 1)[1]
        self.assertIn("        env:\n          VPS_HOST:", deploy_step)
        checkout_before = text.split("      - name: Deploy pilot over SSH and verify HTTPS\n", 1)[0]
        self.assertNotIn("VPS_SSH_KEY: ${{ secrets.VPS_SSH_KEY }}", checkout_before)

    def test_infrastructure_validates_pilot_caddyfile(self):
        text = (ROOT / ".github/workflows/infrastructure.yml").read_text(encoding="utf-8")
        self.assertIn("deploy/pilot/Caddyfile", text)
        self.assertIn("MAILPIT_PASSWORD_HASH=", text)

    def test_admin_documentation_documents_vps_pilot_and_server_move(self):
        installation = INSTALL.read_text(encoding="utf-8")
        admin = ADMIN.read_text(encoding="utf-8")
        self.assertIn("Pilot-Deployment auf eigenem VPS", installation)
        self.assertIn("Pilot-Deployment auf eigenem VPS", admin)
        for text in (installation, admin):
            self.assertIn("deploy-pilot.yml", text)
        for required in (
            "iv-brohltal.bunnybase.de",
            "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS",
            "MAILPIT_PASSWORD_HASH",
            "CADDYFILE",
            "MP_WEBROOT",
            "MP_ALLOWED_HOSTS",
            "Serverwechsel",
            "keine produktive Backup-/Offsite-Lösung",
            "Mailpit-Passwort später selbst ändern",
            "/root/imkerverein-pilot-mailpit-password",
        ):
            self.assertIn(required, installation)
        self.assertIn("Mailpit-Passwort ändern", admin)


if __name__ == "__main__":
    unittest.main()
