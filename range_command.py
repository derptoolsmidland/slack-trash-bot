"""The /trash-range Slack command: bulk-delete a date range in the current channel.

  /trash-range 2024-01-01 2024-12-31   from the first date through the second
  /trash-range before 2023-01-01
  /trash-range after 2024-06-01
  /trash-range all
Add keep-files to leave photos and files alone.

It replies with a preview that only the person who typed it can see, plus a
Delete button. Nothing is deleted until they click it and confirm. Who may use
it is set by TRASH_RANGE_ACCESS in .env: "admins" (the default) or "everyone".
The deleting itself is bulk_delete.py's.
"""
import json
import threading
from datetime import datetime, timedelta

from slack_sdk.errors import SlackApiError

import bulk_delete
from trash_bot import DELETE_ENABLED, TRASH_ACCESS, TRIGGER_EMOJIS, is_admin, log, setting

ACCESS = setting("TRASH_RANGE_ACCESS", "admins").lower()
USAGE = (
    "*How to use /trash-range*\n"
    "• `/trash-range 2024-01-01 2024-12-31`: from the first date through the second\n"
    "• `/trash-range before 2023-01-01` or `/trash-range after 2024-06-01`\n"
    "• `/trash-range all`: the whole channel\n"
    "Add `keep-files` to leave photos and files alone. You'll get a preview first: "
    "nothing is deleted until you click Delete and confirm."
)

# One cleanup per channel at a time.
_running = set()
_lock = threading.Lock()


def parse_range(text):
    """Turn the command text into (after, before, keep_files, label).

    Raises ValueError with a message for the user if it can't.
    """
    words = [w for w in text.lower().split() if w not in ("to", "-", "through")]
    keep_files = "keep-files" in words
    words = [w for w in words if w != "keep-files"]

    if words == ["all"]:
        return None, None, keep_files, "all messages"
    if len(words) == 2 and words[0] == "before":
        return None, bulk_delete.to_timestamp(words[1]), keep_files, f"messages before {words[1]}"
    if len(words) == 2 and words[0] == "after":
        return bulk_delete.to_timestamp(words[1]), None, keep_files, f"messages from {words[1]} on"
    if len(words) == 2:
        start = bulk_delete.to_timestamp(words[0])
        # The second date is included, so stop at the midnight after it.
        end = (datetime.fromtimestamp(bulk_delete.to_timestamp(words[1])) + timedelta(days=1)).timestamp()
        if start >= end:
            raise ValueError("The first date has to be on or before the second.")
        return start, end, keep_files, f"messages from {words[0]} through {words[1]}"
    raise ValueError("I didn't understand that.")


def allowed(client, user_id):
    return ACCESS == "everyone" or is_admin(client, user_id)


def snippet(text, limit=80):
    """Shorten Slack-formatted text without cutting a <@mention> or <link> in half."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if cut.rfind("<") > cut.rfind(">"):
        cut = cut[:cut.rfind("<")]
    return cut.rstrip() + "…"


def preview_message(channel_id, channel_name, label, messages, keep_files, user_id, after, before):
    total, files = bulk_delete.counts(messages)
    date_of = bulk_delete.date_of
    summary = (f"*Preview: {label} in <#{channel_id}>*\n"
               f"{len(messages)} message(s) from {date_of(messages[-1]['ts'])} to {date_of(messages[0]['ts'])}, "
               f"*{total}* counting thread replies")
    if files and not keep_files:
        summary += f", plus *{files}* photo(s)/file(s)"
        if total > len(messages):
            summary += " and any in thread replies"
    summary += (f".\nDeleting takes about {bulk_delete.duration(total + (0 if keep_files else files))}. "
                "*Nothing has been deleted yet.*")

    lines = []
    for m in bulk_delete.sample(messages):
        if m is None:
            lines.append("• …")
            continue
        replies = f" _(+{m['reply_count']} replies)_" if m.get("reply_count") else ""
        lines.append(f"• `{date_of(m['ts'])}` {snippet(bulk_delete.describe(m))}{replies}")

    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": summary}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
    ]
    if files and not keep_files:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
            "Files also disappear from any other channel they were shared in. "
            "Run the command again with `keep-files` added to leave them alone."}]})

    if not DELETE_ENABLED:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
            "Trash Bot is in preview mode, so it can't delete anything yet. Whoever set it up can turn "
            "deleting on with `DELETE_ENABLED=true` in its `.env` file."}]})
        return {"text": f"Preview: {label} in #{channel_name}", "blocks": blocks}

    value = json.dumps({"c": channel_id, "n": channel_name, "a": after, "b": before,
                        "k": keep_files, "u": user_id, "l": label})
    what = f"{total} message(s){'' if keep_files else ' and their photos/files'}"
    blocks.append({"type": "actions", "elements": [
        {
            "type": "button", "action_id": "trash_range_delete", "style": "danger", "value": value,
            "text": {"type": "plain_text", "text": f"Delete {total} messages"},
            "confirm": {
                "title": {"type": "plain_text", "text": "Delete permanently?"},
                "text": {"type": "plain_text", "text": f"This deletes {what} from #{channel_name}. It can't be undone."},
                "confirm": {"type": "plain_text", "text": "Delete"},
                "deny": {"type": "plain_text", "text": "Keep them"},
                "style": "danger",
            },
        },
        {"type": "button", "action_id": "trash_range_cancel", "text": {"type": "plain_text", "text": "Cancel"}},
    ]})
    return {"text": f"Preview: {label} in #{channel_name}", "blocks": blocks}


def run_job(client, p, user_id):
    channel_id = p["c"]
    try:
        messages = bulk_delete.collect(client, channel_id, p["a"], p["b"])
        total, _ = bulk_delete.counts(messages)
        done, files_done, failed, problem = bulk_delete.delete_all(
            client, channel_id, p["n"], messages, total, p["k"], f"slack:{user_id}")
        text = f"Finished deleting {p['l']}: {done} message(s) and {files_done} photo(s)/file(s) removed."
        if failed:
            text += f" {failed} couldn't be deleted (details in the bot's log, trash_bot.log)."
        if problem:
            text += f" {problem}"
    except Exception as e:
        log.exception("trash-range in #%s failed", p["n"])
        text = f"The cleanup stopped because of an error ({e}). Details are in the bot's log, trash_bot.log."
    finally:
        with _lock:
            _running.discard(channel_id)
    try:
        client.chat_postEphemeral(channel=channel_id, user=user_id, text=text)
    except SlackApiError as e:
        log.error("Could not report trash-range result in #%s: %s", p["n"], e.response["error"])


def register(app):
    @app.command("/trash-range")
    def on_command(ack, command, respond, client):
        ack()
        user_id, channel_id = command["user_id"], command["channel_id"]
        text = command.get("text", "").strip()
        if not text or text.lower() == "help":
            respond(USAGE)
            return
        if not allowed(client, user_id):
            text = "Only workspace admins can use /trash-range."
            if TRASH_ACCESS == "everyone":
                emojis = " or ".join(f":{e}:" for e in sorted(TRIGGER_EMOJIS))
                text += f" You can still delete single messages and threads by reacting with {emojis}."
            respond(text)
            return
        try:
            after, before, keep_files, label = parse_range(text)
        except ValueError as e:
            respond(f"{e}\n\n{USAGE}")
            return
        if not keep_files and not bulk_delete.can_delete_files():
            respond("The Trash Bot app doesn't have permission to delete files yet. Ask the admin who set it "
                    "up to update it, or add `keep-files` to the command.")
            return

        try:
            channel_name = client.conversations_info(channel=channel_id)["channel"].get("name", channel_id)
            messages = bulk_delete.collect(client, channel_id, after, before)
        except SlackApiError as e:
            if e.response["error"] in ("not_in_channel", "channel_not_found"):
                respond("I'm not in this channel yet. Type `/invite @Trash Bot`, then try again.")
            else:
                respond(f"Slack wouldn't let me read this channel ({e.response['error']}).")
            return
        if not messages:
            respond(f"There are no {label} in this channel.")
            return
        respond(**preview_message(channel_id, channel_name, label, messages, keep_files, user_id, after, before))

    @app.action("trash_range_cancel")
    def on_cancel(ack, respond):
        ack()
        respond(replace_original=True, text="Cancelled. Nothing was deleted.")

    @app.action("trash_range_delete")
    def on_delete(ack, body, respond, client):
        ack()
        p = json.loads(body["actions"][0]["value"])
        user_id = body["user"]["id"]
        if not DELETE_ENABLED:  # a button from before preview mode was turned back on
            respond(replace_original=False, text="Trash Bot is in preview mode. Nothing was deleted.")
            return
        if user_id != p["u"] or not allowed(client, user_id):
            respond(replace_original=False, text="Only the person who ran this /trash-range can confirm it.")
            return
        with _lock:
            if p["c"] in _running:
                respond(replace_original=False, text="A cleanup is already running in this channel. "
                        "Wait for it to finish, then try again.")
                return
            _running.add(p["c"])
        respond(replace_original=True, text=f"Deleting {p['l']} in <#{p['c']}>… "
                "I'll post here when it's done (only you will see it).")
        threading.Thread(target=run_job, args=(client, p, user_id), daemon=True).start()
