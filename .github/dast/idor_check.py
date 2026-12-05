"""Broken access control test (IDOR / BOLA / privilege escalation) for the DAST job.

No scanner knows which object belongs to whom, so this test sets it up:
- alice owns a direct conversation with bob, a group with bob, a message with
  an attachment, a pending (unsent) upload and a pending friend request to dave;
  she also had a second group with bob and removed him from it;
- bob reported alice's message (so there is a moderation report);
- carol is signed in and has her own conversation with dave, but is not a member
  of anything of alice's and is not friends with alice or bob;
- an anonymous client is not signed in at all.

Every case is a request the actor must NOT be allowed to make. A case passes
("denied") when the app answers with one of its deny codes (401/403/404, or 400
where the app rejects a foreign id as invalid input). A 2xx answer is an IDOR
finding. Any other status is "unexpected": it does not prove that authorization
stopped the request. Cases with an effect check (privilege escalation) are judged
by the result, not the status: the app may answer 200 and ignore the field.
Positive controls run first and prove that the objects exist and that their
owners can reach them, so a 404 really means "denied".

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
    PNG_1PX,
    befriend,
    friend_code,
    multipart_file,
    send_message,
    sign_up,
    upload_png,
)

DENY = {401, 403, 404}
DENY_OR_INVALID = {400, 401, 403, 404}


def setup():
    alice, bob, carol, dave = (sign_up(name) for name in ("alice", "bob", "carol", "dave"))
    befriend(alice, bob)
    befriend(carol, dave)
    alice.request("POST", "/api/friends/requests", {"code": friend_code(dave)})
    _, friends = dave.request("GET", "/api/friends")
    pending_request = next(r for r in friends["incoming"] if r["userId"] == alice.id)["requestId"]

    _, direct = alice.request("POST", "/api/conversations/direct", {"userId": bob.id})
    _, group = alice.request("POST", "/api/conversations", {"name": "IDOR test group", "memberIds": [bob.id]})
    _, sent_file = upload_png(alice, direct["id"])
    message = send_message(alice, direct["id"], "private message", [sent_file["id"]])
    _, pending_file = upload_png(alice, direct["id"])
    _, report = bob.request("POST", f"/api/messages/{message}/report", {"conversationId": direct["id"], "reason": "spam"})
    _, carol_dm = carol.request("POST", "/api/conversations/direct", {"userId": dave.id})

    # Revocation: bob was in this group and could read it, then alice removed him.
    _, former = alice.request("POST", "/api/conversations", {"name": "IDOR former group", "memberIds": [bob.id]})
    send_message(alice, former["id"], "after bob leaves")
    bob.request("GET", f"/api/conversations/{former['id']}/messages")  # still a member: must work
    alice.request("DELETE", f"/api/conversations/{former['id']}/members/{bob.id}")

    ids = {
        "dm": direct["id"],
        "group": group["id"],
        "former_group": former["id"],
        "msg": message,
        "att": sent_file["id"],
        "pending_att": pending_file["id"],
        "friend_request": pending_request,
        "report": report["id"],
        "carol_dm": carol_dm["id"],
    }
    actors = {"alice": alice, "bob": bob, "carol": carol, "anonymous": Client("anonymous")}
    return actors, ids


def case(actor, attempt, method, path, body=None, deny=DENY, check=None):
    return {"actor": actor, "attempt": attempt, "method": method, "path": path,
            "body": body, "deny": deny, "check": check}


def role_unchanged(actors):
    """Effect check: carol must still not be an admin, whatever the status was."""
    _, session = actors["carol"].request("GET", "/api/auth/get-session")
    role = (session or {}).get("user", {}).get("role")
    return ("IDOR", f"role became {role}") if role == "admin" else ("denied", f"role still {role or 'user'}")


def cases(a, ids):
    dm, group, msg, mine = ids["dm"], ids["group"], ids["msg"], ids["carol_dm"]

    def new_message(**extra):
        return {"body": "should not be stored", "clientMessageId": str(uuid.uuid4()), **extra}

    controls = [
        case("alice", "reads her conversation", "GET", f"/api/conversations/{dm}/messages"),
        case("bob", "reads a conversation he is in", "GET", f"/api/conversations/{dm}"),
        case("bob", "downloads an attachment sent to him", "GET", f"/api/attachments/{ids['att']}"),
        case("alice", "previews her own pending upload", "GET", f"/api/attachments/{ids['pending_att']}"),
        case("carol", "reads her own conversation with dave", "GET", f"/api/conversations/{mine}/messages"),
    ]
    deny = [
        # carol, a stranger to alice and bob
        case("carol", "reads alice+bob conversation details", "GET", f"/api/conversations/{dm}"),
        case("carol", "reads their messages", "GET", f"/api/conversations/{dm}/messages"),
        case("carol", "searches their messages", "GET", f"/api/conversations/{dm}/search?q=private"),
        case("carol", "sends a message into their conversation", "POST", f"/api/conversations/{dm}/messages", new_message()),
        case("carol", "edits alice's message", "PATCH", f"/api/messages/{msg}", {"conversationId": dm, "body": "edited by carol"}),
        case("carol", "deletes alice's message", "DELETE", f"/api/messages/{msg}?conversationId={dm}"),
        case("carol", "reacts to alice's message", "POST", f"/api/messages/{msg}/reactions", {"conversationId": dm, "emoji": "\U0001F44D"}),
        case("carol", "reports alice's message", "POST", f"/api/messages/{msg}/report", {"conversationId": dm, "reason": "spam"}),
        case("carol", "marks their conversation as read", "POST", f"/api/conversations/{dm}/read"),
        case("carol", "sends a typing event to them", "POST", f"/api/conversations/{dm}/typing"),
        case("carol", "mutes their conversation", "PATCH", f"/api/conversations/{dm}/membership", {"mutedFor": 1}),
        case("carol", "uploads a file into their conversation", "UPLOAD", f"/api/conversations/{dm}/attachments"),
        case("carol", "downloads alice's sent attachment", "GET", f"/api/attachments/{ids['att']}"),
        case("carol", "downloads alice's pending upload", "GET", f"/api/attachments/{ids['pending_att']}"),
        case("carol", "reads alice's group", "GET", f"/api/conversations/{group}"),
        case("carol", "renames alice's group", "PATCH", f"/api/conversations/{group}", {"name": "renamed by carol"}),
        case("carol", "adds herself to alice's group", "POST", f"/api/conversations/{group}/members", {"userIds": [a["carol"].id]}),
        case("carol", "kicks bob from alice's group", "DELETE", f"/api/conversations/{group}/members/{a['bob'].id}"),
        case("carol", "opens a DM with alice (not friends)", "POST", "/api/conversations/direct", {"userId": a["alice"].id}),
        case("carol", "creates a group with alice in it (not friends)", "POST", "/api/conversations", {"name": "carol's trap", "memberIds": [a["alice"].id]}),
        case("carol", "removes bob as a friend (they are not friends)", "DELETE", f"/api/friends/{a['bob'].id}"),
        case("carol", "accepts alice's request to dave", "POST", f"/api/friends/requests/{ids['friend_request']}/accept"),
        case("carol", "cancels alice's request to dave", "DELETE", f"/api/friends/requests/{ids['friend_request']}"),
        # carol passes her OWN conversation id (membership check passes) with alice's objects
        case("carol", "edits alice's message via her own conversation id", "PATCH", f"/api/messages/{msg}", {"conversationId": mine, "body": "tampered"}),
        case("carol", "deletes alice's message via her own conversation id", "DELETE", f"/api/messages/{msg}?conversationId={mine}"),
        case("carol", "reacts to alice's message via her own conversation id", "POST", f"/api/messages/{msg}/reactions", {"conversationId": mine, "emoji": "\U0001F44D"}),
        case("carol", "reports alice's message via her own conversation id", "POST", f"/api/messages/{msg}/report", {"conversationId": mine, "reason": "spam"}),
        case("carol", "re-sends alice's attachment in her own conversation", "POST", f"/api/conversations/{mine}/messages",
             new_message(attachmentIds=[ids["att"]]), DENY_OR_INVALID),
        case("carol", "re-sends alice's pending upload in her own conversation", "POST", f"/api/conversations/{mine}/messages",
             new_message(attachmentIds=[ids["pending_att"]]), DENY_OR_INVALID),
        case("carol", "quotes alice's message in her own conversation", "POST", f"/api/conversations/{mine}/messages",
             new_message(replyToId=msg), DENY_OR_INVALID),
        # carol and the admin APIs (the app's own and Better Auth's admin plugin)
        case("carol", "lists users (admin API)", "GET", "/api/admin/users"),
        case("carol", "reads reports (admin API)", "GET", "/api/admin/reports"),
        case("carol", "resolves bob's report (admin API)", "POST", f"/api/admin/reports/{ids['report']}", {"action": "dismiss"}),
        case("carol", "reads metrics (admin API)", "GET", "/api/admin/metrics"),
        case("carol", "reads the audit log (admin API)", "GET", "/api/admin/audit"),
        case("carol", "bans alice (admin API)", "POST", f"/api/admin/users/{a['alice'].id}", {"action": "ban"}),
        case("carol", "lists users (Better Auth admin)", "GET", "/api/auth/admin/list-users"),
        case("carol", "makes herself admin (Better Auth admin)", "POST", "/api/auth/admin/set-role",
             {"userId": a["carol"].id, "role": "admin"}, check=role_unchanged),
        case("carol", "bans alice (Better Auth admin)", "POST", "/api/auth/admin/ban-user", {"userId": a["alice"].id}),
        case("carol", "sets her own role via update-user", "POST", "/api/auth/update-user", {"role": "admin"}, check=role_unchanged),
        # Last for carol: if it ever worked, her client would act as alice from here on.
        case("carol", "impersonates alice (Better Auth admin)", "POST", "/api/auth/admin/impersonate-user", {"userId": a["alice"].id}),
        # bob: a member, but not the author of the message nor the group owner
        case("bob", "edits alice's message", "PATCH", f"/api/messages/{msg}", {"conversationId": dm, "body": "edited by bob"}),
        case("bob", "deletes alice's message in their DM", "DELETE", f"/api/messages/{msg}?conversationId={dm}"),
        case("bob", "renames alice's group (not owner)", "PATCH", f"/api/conversations/{group}", {"name": "renamed by bob"}),
        case("bob", "kicks alice from her group", "DELETE", f"/api/conversations/{group}/members/{a['alice'].id}"),
        case("bob", "adds carol to alice's group", "POST", f"/api/conversations/{group}/members", {"userIds": [a["carol"].id]}),
        case("bob", "downloads alice's pending (unsent) upload", "GET", f"/api/attachments/{ids['pending_att']}"),
        # bob after alice removed him from a group: access must end at once
        case("bob", "reads a group he was removed from", "GET", f"/api/conversations/{ids['former_group']}"),
        case("bob", "reads its messages after removal", "GET", f"/api/conversations/{ids['former_group']}/messages"),
        case("bob", "writes to it after removal", "POST", f"/api/conversations/{ids['former_group']}/messages", new_message()),
        # anonymous: no session at all
        case("anonymous", "lists conversations", "GET", "/api/conversations"),
        case("anonymous", "reads alice+bob messages", "GET", f"/api/conversations/{dm}/messages"),
        case("anonymous", "sends a message", "POST", f"/api/conversations/{dm}/messages", new_message()),
        case("anonymous", "downloads alice's attachment", "GET", f"/api/attachments/{ids['att']}"),
    ]
    return controls, deny


def call(client, c):
    if c["method"] == "UPLOAD":
        raw, content_type = multipart_file("dast.png", PNG_1PX, "image/png")
        status, _ = client.request("POST", c["path"], raw=raw, content_type=content_type, expect=None)
        return status
    status, _ = client.request(c["method"], c["path"], c["body"], expect=None)
    return status


def judge(c, status, actors):
    if c["check"]:
        return c["check"](actors)
    if status in c["deny"]:
        return "denied", ""
    if 200 <= status < 300:
        return "IDOR", "request was allowed"
    return "unexpected", "not a deny code"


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
        note = f" ({r['note']})" if r["note"] else ""
        lines.append(
            f"| {r['actor']} | {r['attempt']} | `{r['method']} {r['path'].split('?')[0]}` "
            f"| {r['status']} | {r['result']}{note} |"
        )
    return "\n".join(lines) + "\n", counts


def main(output_path):
    try:
        actors, ids = setup()
        controls, deny = cases(actors, ids)
        for c in controls:
            status = call(actors[c["actor"]], c)
            if not 200 <= status < 300:
                raise DastError(f"positive control failed: {c['actor']} {c['attempt']} -> {status}")
    except (DastError, StopIteration, KeyError, TypeError) as error:
        print(f"::error::IDOR test setup failed: {error}")
        return 2

    results = []
    for c in deny:
        status = call(actors[c["actor"]], c)
        result, note = judge(c, status, actors)
        results.append({
            "actor": c["actor"], "attempt": c["attempt"],
            "method": "POST (file)" if c["method"] == "UPLOAD" else c["method"],
            "path": c["path"], "status": status, "result": result, "note": note,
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
