from unittest.mock import patch

from django.db import DatabaseError
from django.test import SimpleTestCase
from django.urls import reverse


class HealthTests(SimpleTestCase):
    def test_liveness_is_minimal(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post(reverse("health")).status_code, 405)

    def test_no_admin_route(self):
        self.assertEqual(self.client.get("/admin/").status_code, 404)

    def test_readiness_does_not_disclose_database_error(self):
        with patch("config.views.connection") as db_connection:
            db_connection.cursor.side_effect = DatabaseError("internal detail")
            response = self.client.get(reverse("ready"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
