"""Prepares the throwaway app for the Wapiti scan.

Creates two verified users who are friends, a direct conversation, a group
and a message, then writes the OpenAPI file for Wapiti with the real ids of
those objects (the template has __PLACEHOLDER__ values). The scanner's
session cookie and email go to $GITHUB_ENV, masked in the log.

Usage: python3 setup_scan.py <openapi.template.yaml> <output.yaml>
"""

import pathlib
import re
import sys
import uuid

from dast_client import befriend, export_env, send_message, sign_up


def main(template_path, output_path):
    scanner = sign_up("scanner")
    friend = sign_up("friend")
    befriend(scanner, friend)

    _, direct = scanner.request("POST", "/api/conversations/direct", {"userId": friend.id})
    _, group = scanner.request(
        "POST", "/api/conversations", {"name": "DAST group", "memberIds": [friend.id]}
    )
    message_id = send_message(scanner, direct["id"], "hello from the DAST scan")

    values = {
        "__DM_ID__": direct["id"],
        "__GROUP_ID__": group["id"],
        "__MESSAGE_ID__": message_id,
        "__FRIEND_ID__": friend.id,
        "__CLIENT_MESSAGE_ID__": str(uuid.uuid4()),
    }
    text = pathlib.Path(template_path).read_text(encoding="utf-8")
    for placeholder, value in values.items():
        text = text.replace(placeholder, value)
    leftover = sorted(set(re.findall(r"__[A-Z_]+__", text)))
    if leftover:
        raise SystemExit(f"unfilled placeholders in the OpenAPI template: {leftover}")

    output = pathlib.Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")

    export_env(SCANNER_COOKIE=scanner.cookie_value(), SCANNER_EMAIL=scanner.email)
    print(f"Scan data ready: users scanner+friend, dm, group, message; spec written to {output}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
