"""HTTP helpers for the DAST jobs (Python standard library only).

Creates throwaway, email-verified accounts on the app that CI starts with
docker compose, and calls its API the way the browser does: with the session
cookie and the same-origin Origin header the CSRF check requires.
"""

import base64
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

APP = os.environ.get("TARGET", "http://localhost:3000")
MAILPIT = os.environ.get("MAILPIT", "http://localhost:8025")
SESSION_COOKIE = "better-auth.session_token"
# One random password per run for every test account. Never printed or stored.
PASSWORD = f"dast-{uuid.uuid4().hex}"


class DastError(Exception):
    pass


def _read_json(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw.decode(errors="replace")


class Client:
    """One logged-in user with its own cookie jar."""

    def __init__(self, label):
        self.label = label
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.id = None
        self.username = None
        self.email = None

    def request(self, method, path, body=None, expect=(200, 201), raw=None, content_type=None,
                wait_on_429=False):
        """Calls the app; raises DastError unless the status is in `expect` (None = any).

        `body` is sent as JSON; `raw` + `content_type` send any other payload (multipart).
        `wait_on_429` waits out the app's rate limit and retries (used for sign-up and
        sign-in only: Better Auth allows 3 such requests per 10 s from one IP).
        """
        headers = {"Origin": APP}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            data = raw
            headers["Content-Type"] = content_type
        url = path if path.startswith("http") else APP + path
        for attempt in range(8 if wait_on_429 else 1):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self.opener.open(req, timeout=30) as res:
                    status, raw_response, retry_after = res.status, res.read(), None
            except urllib.error.HTTPError as err:
                status, raw_response = err.code, err.read()
                retry_after = err.headers.get("X-Retry-After") or err.headers.get("Retry-After")
            if status != 429 or not wait_on_429:
                break
            delay = min(float(retry_after or 5) + 1, 15)
            print(f"{self.label}: {path} rate limited, retrying in {delay:.0f} s ({attempt + 1}/8)")
            time.sleep(delay)
        payload = _read_json(raw_response)
        if expect is not None and status not in expect:
            raise DastError(f"{self.label}: {method} {path} -> {status}: {str(payload)[:300]}")
        return status, payload

    def cookie_value(self):
        for cookie in self.jar:
            if cookie.name == SESSION_COOKIE:
                return cookie.value
        raise DastError(f"{self.label}: no session cookie")


def _mailpit(path):
    with urllib.request.urlopen(MAILPIT + path, timeout=10) as res:
        return json.loads(res.read())


def verification_link(email, attempts=30):
    """Waits for the verification mail in Mailpit and returns its link."""
    query = urllib.parse.quote(f"to:{email}")
    for _ in range(attempts):
        found = _mailpit(f"/api/v1/search?query={query}")
        if found.get("messages"):
            message = _mailpit(f"/api/v1/message/{found['messages'][0]['ID']}")
            match = re.search(r"https?://\S+", message.get("Text", ""))
            if match:
                return match.group(0)
        time.sleep(1)
    raise DastError(f"no verification mail for {email}")


def sign_up(label):
    """A new user: sign up, open the emailed link, sign in. Returns a logged-in Client."""
    client = Client(label)
    client.username = f"dast_{label}_{uuid.uuid4().hex[:8]}"[:24]
    client.email = f"{client.username}@dast.test"
    client.request(
        "POST",
        "/api/auth/sign-up/email",
        {
            "name": client.username,
            "username": client.username,
            "email": client.email,
            "password": PASSWORD,
            "callbackURL": "/verify-email",
        },
        wait_on_429=True,
    )
    client.request("GET", verification_link(client.email), expect=None)
    client.request(
        "POST", "/api/auth/sign-in/email", {"email": client.email, "password": PASSWORD},
        wait_on_429=True,
    )
    _, session = client.request("GET", "/api/auth/get-session")
    if not isinstance(session, dict) or not session.get("user"):
        raise DastError(f"{label}: not signed in after verification")
    client.id = session["user"]["id"]
    return client


def befriend(requester, addressee):
    """requester sends a friend request with addressee's code; addressee accepts it."""
    _, code = addressee.request("GET", "/api/me/friend-code")
    requester.request("POST", "/api/friends/requests", {"code": code["code"]})
    _, friends = addressee.request("GET", "/api/friends")
    request = next(r for r in friends["incoming"] if r["userId"] == requester.id)
    addressee.request("POST", f"/api/friends/requests/{request['requestId']}/accept")


def send_message(client, conversation_id, body, attachment_ids=()):
    _, message = client.request(
        "POST",
        f"/api/conversations/{conversation_id}/messages",
        {"body": body, "clientMessageId": str(uuid.uuid4()), "attachmentIds": list(attachment_ids)},
    )
    return message["id"]


# Smallest valid PNG (1x1 px): the app checks uploads by their magic bytes.
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def multipart_file(filename, content, mime):
    """(body, content_type) of a multipart form with one `file` field, as the browser sends it."""
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n"
    ).encode()
    return head + content + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def upload_png(client, conversation_id, expect=(200, 201)):
    raw, content_type = multipart_file("dast.png", PNG_1PX, "image/png")
    return client.request(
        "POST", f"/api/conversations/{conversation_id}/attachments",
        raw=raw, content_type=content_type, expect=expect,
    )


def friend_code(client):
    _, code = client.request("GET", "/api/me/friend-code")
    return code["code"]


def export_env(**values):
    """Masks the values in the job log and makes them available to later steps."""
    env_file = os.environ.get("GITHUB_ENV")
    for name, value in values.items():
        print(f"::add-mask::{value}")
        if env_file:
            with open(env_file, "a", encoding="utf-8") as fh:
                fh.write(f"{name}={value}\n")
