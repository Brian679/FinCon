import json
import uuid
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import override_settings
from rest_framework.test import APIClient

from core import push
from core.models import DeviceToken, Notification

from .base import CouncilTestCase


def fake_service_account():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return json.dumps({"type": "service_account", "project_id": "crdc-test", "private_key": pem,
                       "client_email": "push@crdc-test.iam.gserviceaccount.com", "token_uri": "https://oauth2.googleapis.com/token"})


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self.body).encode()


class PushTests(CouncilTestCase):
    def api(self, username, app):
        c = APIClient()
        r = c.post("/api/v1/auth/login/", {"username": username, "password": "Chipinge@2026", "app": app}, format="json")
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
        return c

    def register(self, username, app, token):
        r = self.api(username, app).post("/api/v1/sync/push/", {"operations": [
            {"op_id": str(uuid.uuid4()), "type": "device.register", "payload": {"token": token, "app": app.upper()}}]}, format="json")
        return r.data["results"][0]

    def test_phones_register_their_token(self):
        self.assertEqual(self.register("resident", "client", "tok-A")["status"], "applied")
        self.assertEqual(self.register("ceo", "council", "tok-B")["status"], "applied")
        self.assertEqual(DeviceToken.objects.get(token="tok-A").user.username, "resident")
        self.assertEqual(DeviceToken.objects.get(token="tok-B").app, "COUNCIL")
        # the same phone signed in by someone else moves to that person
        self.register("treasurer", "council", "tok-B")
        self.assertEqual(DeviceToken.objects.get(token="tok-B").user.username, "treasurer")

    def test_no_push_without_firebase_credentials(self):
        DeviceToken.objects.create(user=self.user("ceo"), token="tok-C", app="COUNCIL")
        with mock.patch("urllib.request.urlopen") as op, self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(recipient=self.user("ceo"), title="Voucher awaits", body="PV-1")
        op.assert_not_called()

    def test_new_notification_is_pushed_and_dead_tokens_removed(self):
        ceo = self.user("ceo")
        DeviceToken.objects.create(user=ceo, token="good", app="COUNCIL")
        DeviceToken.objects.create(user=ceo, token="dead", app="COUNCIL")
        sent = []

        def fake_urlopen(req, timeout=None):
            if "oauth2" in req.full_url:
                return FakeResponse({"access_token": "ya29.test", "expires_in": 3600})
            msg = json.loads(req.data)["message"]
            sent.append(msg)
            self.assertEqual(req.headers["Authorization"], "Bearer ya29.test")
            if msg["token"] == "dead":
                import urllib.error
                raise urllib.error.HTTPError(req.full_url, 404, "Not found", {}, __import__("io").BytesIO(b'{"error":{"status":"NOT_FOUND","details":[{"errorCode":"UNREGISTERED"}]}}'))
            return FakeResponse({"name": "projects/crdc-test/messages/1"})

        push._token.update(value="", expires=0)
        with override_settings(FIREBASE_CREDENTIALS=fake_service_account(), FIREBASE_PUSH_SYNC=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), self.captureOnCommitCallbacks(execute=True):
            n = Notification.objects.create(recipient=ceo, title="Payment voucher PV-2026-0001 awaits your approval", body="USD 1.00")
        self.assertEqual(len(sent), 2)
        data = sent[0]["data"]
        self.assertEqual((data["kind"], data["id"], data["title"]), ("notification", str(n.pk), n.title))
        self.assertEqual(sent[0]["android"]["priority"], "HIGH")
        self.assertTrue(DeviceToken.objects.filter(token="good").exists())
        self.assertFalse(DeviceToken.objects.filter(token="dead").exists())
