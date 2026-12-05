"""Broken access control test (IDOR / BOLA) for the DAST job.

No scanner knows which object belongs to whom, so this test sets it up:
- alice owns a direct conversation with bob, a group with bob, a message with
  an attachment, a pending (unsent) upload and a pending friend request to dave;
- carol is signed in but is nobody's friend and a member of nothing;
- an anonymous client is not signed in at all.

Every "deny" case is a request the actor must NOT be allowed to make; the app has
to answer 401, 403 or 404. A 2xx answer is an IDOR finding. Any other status
(400, 409, 429, 5xx) is "unexpected": it does not prove that authorization
stopped the request. Positive controls run first and prove that the objects
exist and that their owners can reach them, so a 404 really means "denied".

Writes <output>.json and a table to $GITHUB_STEP_SUMMARY.
Exit code 0 = the test ran (the DAST gate judges the findings),
          2 = setup or a positive control failed (the result would be meaningless).

Usage: python3 idor_check.py <output.json>
"""

import json
import os
import pathlib
import sys
import uuid

from dast_client import (
    Client,
    DastError,
    befriend,
    friend_code,
    multipart_file,
    PNG_1PX,
    send_message,
    sign_up,
    upload_png,
)

DENIED = {401, 403, 404}


def setup():
    alice, bob, carol, dave = (sign_up(name) for name in ("alice", "bob", "carol", "dave"))
    befriend(alice, bob)
    alice.request("POST", "/api/friends/requests", {"code": friend_code(dave)})
    _, friends = dave.request("GET", "/api/friends")
    pending_request = next(r for r in friends["incoming"] if r["userId"] == alice.id)["requestId"]

    _, direct = alice.request("POST", "/api/conversations/direct", {"userId": bob.id})
    _, group = alice.request(
        "POST", "/api/conversations", {"name": "IDOR test group", "memberIds": [bob.id]}
    )
    _, sent_file = upload_png(alice, direct["id"])
    message = send_message(alice, direct["id"], "private message", [sent_file["id"]])
    _, pending_file = upload_png(alice, direct["id"])

    ids = {
        "dm": direct["id"],
        "group": group["id"],
        "msg": message,
        "att": sent_file["id"],
        "pending_att": pending_file["id"],
        "friend_request": pending_request,
    }
    actors = {"alice": alice, "bob": bob, "carol": carol, "anonymous": Client("anonymous")}
    return actors, ids


def cases(a, ids):
    """(actor, description, method, path, json_body). `a` maps actor name -> Client."""
    dm, group, msg = ids["dm"], ids["group"], ids["msg"]
    new_message = {"body": "should not be stored", "clientMessageId": str(uuid.uuid4())}
    controls = [
        ("alice", "reads her conversation", "GET", f"/api/conversations/{dm}/messages", None),
        ("bob", "reads a conversation he is in", "GET", f"/api/conversations/{dm}", None),
        ("bob", "downloads an attachment sent to him", "GET", f"/api/attachments/{ids['att']}", None),
        ("alice", "previews her own pending upload", "GET", f"/api/attachments/{ids['pending_att']}", None),
    ]
    deny = [
        # carol: signed in, but not a member of anything and nobody's friend
        ("carol", "reads alice+bob conversation details", "GET", f"/api/conversations/{dm}", None),
        ("carol", "reads their messages", "GET", f"/api/conversations/{dm}/messages", None),
        ("carol", "searches their messages", "GET", f"/api/conversations/{dm}/search?q=private", None),
        ("carol", "sends a message into their conversation", "POST", f"/api/conversations/{dm}/messages", new_message),
        ("carol", "edits alice's message", "PATCH", f"/api/messages/{msg}", {"conversationId": dm, "body": "edited by carol"}),
        ("carol", "deletes alice's message", "DELETE", f"/api/messages/{msg}?conversationId={dm}", None),
        ("carol", "reacts to alice's message", "POST", f"/api/messages/{msg}/reactions", {"conversationId": dm, "emoji": "\U0001F44D"}),
        ("carol", "reports alice's message", "POST", f"/api/messages/{msg}/report", {"conversationId": dm, "reason": "spam"}),
        ("carol", "marks their conversation as read", "POST", f"/api/conversations/{dm}/read", None),
        ("carol", "sends a typing event to them", "POST", f"/api/conversations/{dm}/typing", None),
        ("carol", "mutes their conversation", "PATCH", f"/api/conversations/{dm}/membership", {"mutedFor": 1}),
        ("carol", "uploads a file into their conversation", "UPLOAD", f"/api/conversations/{dm}/attachments", None),
        ("carol", "downloads alice's sent attachment", "GET", f"/api/attachments/{ids['att']}", None),
        ("carol", "downloads alice's pending upload", "GET", f"/api/attachments/{ids['pending_att']}", None),
        ("carol", "reads alice's group", "GET", f"/api/conversations/{group}", None),
        ("carol", "renames alice's group", "PATCH", f"/api/conversations/{group}", {"name": "renamed by carol"}),
        ("carol", "adds herself to alice's group", "POST", f"/api/conversations/{group}/members", {"userIds": [a["carol"].id]}),
        ("carol", "kicks bob from alice's group", "DELETE", f"/api/conversations/{group}/members/{a['bob'].id}", None),
        ("carol", "opens a DM with alice (not friends)", "POST", "/api/conversations/direct", {"userId": a["alice"].id}),
        ("carol", "accepts alice's request to dave", "POST", f"/api/friends/requests/{ids['friend_request']}/accept", None),
        ("carol", "cancels alice's request to dave", "DELETE", f"/api/friends/requests/{ids['friend_request']}", None),
        ("carol", "lists users (admin API)", "GET", "/api/admin/users", None),
        ("carol", "reads reports (admin API)", "GET", "/api/admin/reports", None),
        ("carol", "reads metrics (admin API)", "GET", "/api/admin/metrics", None),
        ("carol", "reads the audit log (admin API)", "GET", "/api/admin/audit", None),
        ("carol", "bans alice (admin API)", "POST", f"/api/admin/users/{a['alice'].id}", {"action": "ban"}),
        # bob: a member, but not the author of the message nor the group owner
        ("bob", "edits alice's message", "PATCH", f"/api/messages/{msg}", {"conversationId": dm, "body": "edited by bob"}),
        ("bob", "deletes alice's message in their DM", "DELETE", f"/api/messages/{msg}?conversationId={dm}", None),
        ("bob", "renames alice's group (not owner)", "PATCH", f"/api/conversations/{group}", {"name": "renamed by bob"}),
        ("bob", "kicks alice from her group", "DELETE", f"/api/conversations/{group}/members/{a['alice'].id}", None),
        ("bob", "adds carol to alice's group", "POST", f"/api/conversations/{group}/members", {"userIds": [a["carol"].id]}),
        ("bob", "downloads alice's pending (unsent) upload", "GET", f"/api/attachments/{ids['pending_att']}", None),
        # anonymous: no session at all
        ("anonymous", "lists conversations", "GET", "/api/conversations", None),
        ("anonymous", "reads alice+bob messages", "GET", f"/api/conversations/{dm}/messages", None),
        ("anonymous", "sends a message", "POST", f"/api/conversations/{dm}/messages", new_message),
        ("anonymous", "downloads alice's attachment", "GET", f"/api/attachments/{ids['att']}", None),
    ]
    return controls, deny


def call(client, method, path, body):
    if method == "UPLOAD":
        raw, content_type = multipart_file("dast.png", PNG_1PX, "image/png")
        status, _ = client.request("POST", path, raw=raw, content_type=content_type, expect=None)
        return status
    status, _ = client.request(method, path, body, expect=None)
    return status


def verdict(status):
    if status in DENIED:
        return "denied"
    if 200 <= status < 300:
        return "IDOR"
    return "unexpected"


def summary_table(results):
    counts = {k: sum(r["result"] == k for r in results) for k in ("denied", "IDOR", "unexpected")}
    lines = [
        "## IDOR / broken access control",
        "",
        f"{len(results)} forbidden requests: {counts['denied']} denied, "
        f"**{counts['IDOR']} allowed (IDOR)**, {counts['unexpected']} unexpected.",
        "",
        "| Actor | Attempt | Request | Status | Result |",
        "|---|---|---|---|---|",
    ]
    order = {"IDOR": 0, "unexpected": 1, "denied": 2}
    for r in sorted(results, key=lambda r: order[r["result"]]):
        lines.append(
            f"| {r['actor']} | {r['attempt']} | `{r['method']} {r['path'].split('?')[0]}` "
            f"| {r['status']} | {r['result']} |"
        )
    return "\n".join(lines) + "\n", counts


def main(output_path):
    try:
        actors, ids = setup()
        controls, deny = cases(actors, ids)
        for actor, attempt, method, path, body in controls:
            status = call(actors[actor], method, path, body)
            if not 200 <= status < 300:
                raise DastError(f"positive control failed: {actor} {attempt} -> {status}")
    except (DastError, StopIteration, KeyError) as error:
        print(f"::error::IDOR test setup failed: {error}")
        return 2

    results = []
    for actor, attempt, method, path, body in deny:
        status = call(actors[actor], method, path, body)
        results.append({
            "actor": actor, "attempt": attempt, "method": "POST (file)" if method == "UPLOAD" else method,
            "path": path, "status": status, "result": verdict(status),
        })

    output = pathlib.Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    text, counts = summary_table(results)
    output.write_text(json.dumps({"counts": counts, "results": results}, indent=2), encoding="utf-8")
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.exit(main(sys.argv[1]))
