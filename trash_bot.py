"""Trash Bot: react to a message with an emoji to delete it and its whole thread.

The emoji is :wastebasket: unless TRASH_EMOJIS says otherwise. Until DELETE_ENABLED
is true the bot only logs what it would delete. TRASH_ACCESS sets whose reactions
count: workspace admins (the default) or everyone in the channel. Every delete is
logged to trash_bot.log (who, where, how many messages) as an audit trail.

Reactions added while the bot was off or the PC was asleep are picked up by a
catch-up sweep that runs at startup and then every CATCH_UP_EVERY_MINUTES.
"""
import logging
import os
import sys
import threading
import time
import unicodedata

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler

# Auto-start runs from another working directory, so resolve files from here.
HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))
# Where the log and previews go. The Docker container points this at a volume,
# so they survive rebuilds; otherwise it's this folder.
DATA_DIR = os.environ.get("DATA_DIR") or HERE


def setting(name, default):
    """A setting from .env, treating one that's there but blank as not set."""
    return os.environ.get(name, "").strip() or default


def emoji_name(text):
    """The bare name: ":+1::skin-tone-2:" becomes "+1"."""
    return text.strip().strip(":").split("::")[0].lower()


TRIGGER_EMOJIS = {emoji_name(e) for e in setting("TRASH_EMOJIS", "wastebasket").split(",")} - {""}
CATCH_UP_EVERY_MINUTES = float(setting("CATCH_UP_EVERY_MINUTES", "30"))
DELETE_ENABLED = setting("DELETE_ENABLED", "false").lower() in ("true", "yes", "on", "1")
# Anything but "everyone" means admins only, so a typo can't open it up.
TRASH_ACCESS = setting("TRASH_ACCESS", "admins").lower()

log_handlers = [logging.FileHandler(os.path.join(DATA_DIR, "trash_bot.log"), encoding="utf-8")]
if sys.stderr:  # pythonw, used for auto-start, has no console
    log_handlers.append(logging.StreamHandler())
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=log_handlers)
log = logging.getLogger("trash_bot")

for key, prefix in (("SLACK_APP_TOKEN", "xapp-"), ("SLACK_BOT_TOKEN", "xoxb-"), ("SLACK_ADMIN_USER_TOKEN", "xoxp-")):
    token = os.environ.get(key, "")
    if not token.startswith(prefix) or token.endswith("..."):
        log.error("%s in .env is missing or isn't the right token: it should start with %s (see README.md)", key, prefix)
        sys.exit(1)
if not TRIGGER_EMOJIS or any(unicodedata.category(c) == "So" for e in TRIGGER_EMOJIS for c in e):
    log.error("TRASH_EMOJIS needs emoji names, like wastebasket or your-custom-emoji, not the pictures. "
              "Hover over an emoji in Slack to see its name.")
    sys.exit(1)

# Token verification is skipped here so that importing doesn't need the network;
# wait_for_slack() checks the connection at startup instead.
app = App(token=os.environ["SLACK_BOT_TOKEN"], token_verification_enabled=False)
app.client.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=5))

# A bot token can only delete the bot's own messages, so deletes go through an
# admin's user token, which can delete anyone's.
admin = WebClient(token=os.environ["SLACK_ADMIN_USER_TOKEN"])
admin.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=5))

# Several people (or a reaction and a sweep) trashing the same message at once
# should only delete it once.
_in_progress = set()
_lock = threading.Lock()


def paged(method, key, **kwargs):
    """Yield every item from a cursor-paginated Slack API method."""
    cursor = None
    while True:
        resp = method(cursor=cursor, limit=200, **kwargs)
        yield from resp[key]
        cursor = resp.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            return


def is_admin(client, user_id):
    user = client.users_info(user=user_id)["user"]
    return bool(user.get("is_admin") or user.get("is_owner") or user.get("is_primary_owner"))


def may_trash(client, user_id):
    return TRASH_ACCESS == "everyone" or is_admin(client, user_id)


def messages_to_delete(client, channel, ts):
    """Return the timestamps to delete: replies first, the parent last.

    Deleting the parent first would leave its replies behind under a
    "This message was deleted" placeholder.
    """
    messages = list(paged(client.conversations_replies, "messages", channel=channel, ts=ts))
    if not messages:
        return []
    first = messages[0]
    if first["ts"] != ts or first.get("thread_ts", ts) != ts:
        # The reaction is on a reply inside a thread: delete only that reply.
        return [ts]
    replies = [m["ts"] for m in messages[1:]]
    return list(reversed(replies)) + [ts]


def delete(channel, ts):
    try:
        admin.chat_delete(channel=channel, ts=ts)
        return True
    except SlackApiError as e:
        if e.response["error"] == "message_not_found":
            return True
        log.error("Could not delete channel=%s ts=%s: %s", channel, ts, e.response["error"])
        return False


def trash(client, channel, ts, by):
    """Delete a message, and its whole thread if it starts one."""
    with _lock:
        if (channel, ts) in _in_progress:
            return
        _in_progress.add((channel, ts))

    try:
        targets = messages_to_delete(client, channel, ts)
        if not DELETE_ENABLED:
            log.info("Preview mode: user=%s channel=%s ts=%s would delete %d message(s)", by, channel, ts, len(targets))
            return
        log.info("user=%s channel=%s ts=%s deleting %d message(s)", by, channel, ts, len(targets))
        failed = sum(not delete(channel, t) for t in targets)
        if failed:
            log.warning("channel=%s ts=%s: %d of %d deletes failed", channel, ts, failed, len(targets))
    except SlackApiError as e:
        # Already gone, e.g. a trashed reply in a thread whose parent was trashed too.
        if e.response["error"] not in ("thread_not_found", "message_not_found"):
            log.error("channel=%s ts=%s: %s", channel, ts, e.response["error"])
    finally:
        with _lock:
            _in_progress.discard((channel, ts))


@app.event("reaction_added")
def on_reaction(event, client):
    item = event["item"]
    if item.get("type") != "message":
        return
    emoji = emoji_name(event["reaction"])
    if emoji not in TRIGGER_EMOJIS:
        if not DELETE_ENABLED:  # shows the exact name to put in TRASH_EMOJIS
            log.info("Preview mode: saw :%s:, which isn't a trigger emoji", emoji)
        return
    if not may_trash(client, event["user"]):
        log.info("user=%s channel=%s ts=%s ignored: not an admin", event["user"], item["channel"], item["ts"])
        return
    trash(client, item["channel"], item["ts"], event["user"])


def search_trashed():
    """Every message with a trigger emoji on it, however old, via Slack search.

    Search runs as the admin, so it covers what the admin can see.
    """
    for emoji in TRIGGER_EMOJIS:
        page = 1
        while True:
            resp = admin.search_messages(query=f"has::{emoji}:", sort="timestamp", count=100, page=page)
            results = resp["messages"]
            yield from results["matches"]
            if page >= results.get("paging", {}).get("pages", 1):
                break
            page += 1


def bot_channel_ids(client):
    return {
        c["id"]
        for c in paged(
            client.users_conversations, "channels",
            types="public_channel,private_channel,mpim", exclude_archived=True,
        )
    }


def reactors(client, channel, ts):
    """Everyone who put a trigger emoji on a message."""
    try:
        message = client.reactions_get(channel=channel, timestamp=ts, full=True)["message"]
    except SlackApiError as e:
        if e.response["error"] == "message_not_found":  # search can lag behind deletes
            return set()
        raise
    return {u for r in message.get("reactions", []) if emoji_name(r["name"]) in TRIGGER_EMOJIS for u in r["users"]}


def sweep(client):
    """Every message with a trigger emoji, as (search result, why it's skipped or None)."""
    bot_channels = bot_channel_ids(client)
    # Collect first: deleting while paging through search can skip results. The
    # dict drops repeats, since a message can have more than one trigger emoji.
    found = {(m["channel"]["id"], m["ts"]): m for m in search_trashed()}
    allowed = {}  # look each person up once per sweep

    def ok(user):
        if user not in allowed:
            allowed[user] = may_trash(client, user)
        return allowed[user]

    results = []
    for (cid, ts), m in found.items():
        skip = None
        if cid not in bot_channels:
            skip = "bot not in channel"
        elif TRASH_ACCESS != "everyone" and not any(ok(u) for u in reactors(client, cid, ts)):
            skip = "no admin reacted"
        results.append((m, skip))
    return results


def preview(client):
    """Print what the catch-up sweep would delete, without deleting anything."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    results = sweep(client)
    will_delete = sum(skip is None for _, skip in results)
    print(f"{len(results)} message(s) have a trash emoji. {will_delete} would be deleted.\n")
    for m, skip in results:
        when = time.strftime("%Y-%m-%d", time.localtime(float(m["ts"])))
        where = "#" + m["channel"].get("name", m["channel"]["id"])
        status = f"skipped: {skip}" if skip else "WILL DELETE"
        text = " ".join(m.get("text", "").split())[:70]
        print(f"{when}  {where:<22} {status:<28} {text}\n            {m.get('permalink', '')}")


def catch_up(client):
    """Delete every message that still has a trigger emoji on it.

    This catches reactions added while the bot wasn't listening, on messages of
    any age. Only channels the bot has been invited to are touched.
    """
    found = [(m["channel"]["id"], m["ts"]) for m, skip in sweep(client) if skip is None]

    if not DELETE_ENABLED:
        log.info("Preview mode: %d message(s) already have a trigger emoji and would be deleted. "
                 "Run trash_bot.py --preview to list them.", len(found))
        return
    if found:
        log.info("Catch-up: %d trashed message(s) found", len(found))
    for cid, ts in found:
        trash(client, cid, ts, "(catch-up)")


def catch_up_forever(client):
    while True:
        try:
            catch_up(client)
        except Exception:
            log.exception("Catch-up sweep failed")
        time.sleep(CATCH_UP_EVERY_MINUTES * 60)


def wait_for_slack():
    """Right after logon the network may not be up yet, so keep trying."""
    while True:
        try:
            return admin.auth_test()
        except SlackApiError:
            raise  # Slack answered, e.g. a bad token: retrying won't help
        except Exception as e:
            log.warning("Can't reach Slack yet (%s), retrying in 30s", e)
            time.sleep(30)


if __name__ == "__main__":
    if "--preview" in sys.argv:
        preview(app.client)
        sys.exit()
    # range_command and bulk_delete import this file as "trash_bot"; let them
    # share this running copy instead of loading a second one.
    sys.modules["trash_bot"] = sys.modules[__name__]
    import range_command

    range_command.register(app)
    try:
        who = wait_for_slack()
        log.info("Deleting as %s; trigger emoji(s): %s; who can use them: %s; local time: %s",
                 who["user"], ", ".join(sorted(TRIGGER_EMOJIS)),
                 "everyone" if TRASH_ACCESS == "everyone" else "admins", time.strftime("%Y-%m-%d %H:%M %Z"))
        if not DELETE_ENABLED:
            log.warning("PREVIEW MODE: nothing will be deleted until DELETE_ENABLED=true is set in .env")
        threading.Thread(target=catch_up_forever, args=(app.client,), daemon=True).start()
        SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()
    except Exception:
        log.exception("Trash Bot stopped")
        raise
