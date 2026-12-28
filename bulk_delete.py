"""Bulk-delete old messages from a channel, with a preview first.

Without --delete this only previews: it counts the messages, shows a sample and
saves the full list to a spreadsheet in the previews folder. With --delete it
previews, then asks you to type DELETE before removing anything.

Trash Bot must be in the channel (/invite @Trash Bot). A message that starts a
thread is deleted together with all of its replies, and photos and files
attached to the messages are deleted too (unless --keep-files). Deletes are
permanent. The /trash-range Slack command (range_command.py) uses the same code.
"""
import argparse
import csv
import getpass
import os
import sys
from datetime import datetime

from slack_sdk.errors import SlackApiError

from trash_bot import DATA_DIR, DELETE_ENABLED, admin, app, delete, log, paged

EXAMPLES = """examples:
  python bulk_delete.py --channel general --before 2022-01-01
  python bulk_delete.py --channel general --after 2019-01-01 --before 2020-01-01 --delete
  python bulk_delete.py --channel old-project --all --delete
"""
DELETES_PER_MINUTE = 50  # Slack's limit for chat.delete and files.delete
GIVE_UP_AFTER_FAILURES = 20  # in a row: something is wrong, e.g. a permission


def to_timestamp(text):
    """Midnight local time at the start of a YYYY-MM-DD date."""
    try:
        return datetime.strptime(text, "%Y-%m-%d").timestamp()
    except ValueError:
        raise ValueError(f"{text!r} isn't a date like 2022-01-31")


def day(text):
    try:
        return to_timestamp(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def date_of(ts):
    return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")


def attached_files(m):
    """Files on a message that still exist."""
    return [f for f in m.get("files", []) if f.get("id") and f.get("mode") != "tombstone"]


def describe(m):
    """The message text, or what was attached if there's no text."""
    text = m.get("text", "").strip()
    files = [f.get("name") or f.get("title") or "file" for f in m.get("files", [])]
    if files:
        text = f"{text} [file: {', '.join(files)}]".strip()
    return text or "[no text]"


def counts(messages):
    """(messages including thread replies, files on the top-level messages)"""
    total = sum(1 + m.get("reply_count", 0) for m in messages)
    files = sum(len(attached_files(m)) for m in messages)
    return total, files


def duration(deletes):
    minutes = deletes / DELETES_PER_MINUTE
    return f"{minutes / 60:.1f} hours" if minutes >= 90 else f"{max(1, round(minutes))} minute(s)"


def sample(messages):
    """Up to 5 oldest and 5 newest messages, oldest first; None marks the gap."""
    oldest_first = messages[::-1]
    return oldest_first if len(oldest_first) <= 10 else oldest_first[:5] + [None] + oldest_first[-5:]


def can_delete_files():
    resp = admin.auth_test()
    return "files:write" in resp.headers.get("x-oauth-scopes", "").split(",")


def delete_file(file_id):
    try:
        admin.files_delete(file=file_id)
        return True
    except SlackApiError as e:
        if e.response["error"] in ("file_not_found", "file_deleted"):
            return True
        log.error("Could not delete file=%s: %s", file_id, e.response["error"])
        return False


def find_channel(client, name):
    """Look up a channel the bot is in, by name or ID."""
    name = name.lstrip("#")
    for channel in paged(
        client.users_conversations, "channels",
        types="public_channel,private_channel,mpim", exclude_archived=True,
    ):
        if name in (channel["id"], channel.get("name")):
            return channel
    return None


def collect(client, channel_id, after=None, before=None):
    """Top-level messages in the date range, newest first."""
    kwargs = {}
    if after:
        kwargs["oldest"] = str(after)
    if before:
        kwargs["latest"] = str(before)
    return list(paged(client.conversations_history, "messages", channel=channel_id, **kwargs))


def thread_of(client, channel_id, m):
    """The message and its replies, replies first.

    Deleting the parent first would leave its replies behind under a
    "This message was deleted" placeholder.
    """
    if not m.get("reply_count"):
        return [m]
    try:
        thread = list(paged(client.conversations_replies, "messages", channel=channel_id, ts=m["ts"]))
    except SlackApiError:
        return [m]  # thread already gone; just make sure the message is too
    return [r for r in thread if r["ts"] != m["ts"]][::-1] + [m]


def write_preview(messages, channel_name):
    folder = os.path.join(DATA_DIR, "previews")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{channel_name}_{datetime.now():%Y-%m-%d_%H%M%S}.csv")
    # utf-8-sig so Excel shows emoji and accents correctly.
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "user", "thread replies", "text"])
        for m in reversed(messages):
            writer.writerow([date_of(m["ts"]), m.get("user") or m.get("username", ""), m.get("reply_count", 0), describe(m)])
    return path


def show_preview(messages, channel_name, keep_files):
    if not messages:
        print(f"#{channel_name}: no messages in that date range.")
        return 0
    total, files = counts(messages)
    print(f"#{channel_name}: {len(messages)} message(s) from {date_of(messages[-1]['ts'])} "
          f"to {date_of(messages[0]['ts'])}, {total} including thread replies.")
    for m in sample(messages):
        if m is None:
            print("  ...")
            continue
        text = " ".join(describe(m).split())[:80]
        replies = f" (+{m['reply_count']} replies)" if m.get("reply_count") else ""
        print(f"  {date_of(m['ts'])}  {text}{replies}")

    if files and not keep_files:
        more = ", plus any in thread replies" if total > len(messages) else ""
        print(f"\n{files} attached photo(s)/file(s) will be deleted too{more}. A file shared in other "
              "channels disappears from those as well. Add --keep-files to leave files alone.")
    print(f"\nFull list: {write_preview(messages, channel_name)}")
    print(f"Deleting would take about {duration(total + (0 if keep_files else files))}.")
    return total


def delete_all(client, channel_id, channel_name, messages, total, keep_files, who, on_progress=None):
    """Delete the messages, their threads and (unless keep_files) their files.

    Returns (messages deleted, files deleted, failures, why it stopped early or None).
    """
    log.info("bulk: %s started deleting %d message(s) in #%s%s", who, total, channel_name,
             " (keeping files)" if keep_files else " and their files")
    done = files_done = failed = in_a_row = 0
    problem = None

    def tally(ok):
        nonlocal failed, in_a_row
        failed += not ok
        in_a_row = 0 if ok else in_a_row + 1
        if in_a_row >= GIVE_UP_AFTER_FAILURES:
            raise RuntimeError(f"{in_a_row} deletes failed in a row, stopping. See trash_bot.log for why.")
        return ok

    try:
        for m in messages:
            for msg in thread_of(client, channel_id, m):
                done += tally(delete(channel_id, msg["ts"]))
                if not keep_files:
                    for f in attached_files(msg):
                        files_done += tally(delete_file(f["id"]))
            if on_progress:
                on_progress(done, files_done, failed)
    except RuntimeError as e:
        problem = str(e)
    except KeyboardInterrupt:
        problem = "Stopped. Run the same command again to continue where it left off."
    finally:
        log.info("bulk: %s deleted %d message(s) and %d file(s) in #%s (%d failed)",
                 who, done, files_done, channel_name, failed)
    return done, files_done, failed, problem


def run(client, args, confirm=input):
    channel = find_channel(client, args.channel)
    if not channel:
        print(f"Trash Bot isn't in a channel called {args.channel!r}. "
              "In Slack, open the channel and type /invite @Trash Bot, then try again.")
        return 1

    name = channel.get("name", channel["id"])
    messages = collect(client, channel["id"], args.after, args.before)
    total = show_preview(messages, name, args.keep_files)
    if not total:
        return 0
    if not args.keep_files and not can_delete_files():
        print("\nThe Slack app doesn't have permission to delete files yet. Update the app from "
              "manifest.yml and reinstall it (see README), or add --keep-files.")
        return 1
    if not args.delete:
        print("\nNothing was deleted. Add --delete to the same command to delete these.")
        return 0
    if not DELETE_ENABLED:
        print("\nNothing was deleted: Trash Bot is in preview mode. Set DELETE_ENABLED=true in .env first.")
        return 1

    print(f"\nThis permanently deletes {total} message(s) from #{name}"
          f"{'' if args.keep_files else ' and their files'}. It can't be undone.")
    try:
        answer = confirm("Type DELETE to go ahead: ")
    except EOFError:
        answer = ""
    if answer.strip() != "DELETE":
        print("Cancelled, nothing was deleted.")
        return 0

    def progress(done, files_done, failed):
        print(f"\r  {done} of about {total} messages deleted, {files_done} files, {failed} failed",
              end="", flush=True)

    *_, problem = delete_all(client, channel["id"], name, messages, total, args.keep_files,
                             getpass.getuser(), progress)
    print(f"\n{problem or 'Done.'}")
    return 0


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Bulk-delete messages from a Slack channel. Previews only, unless you add --delete.",
        epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--channel", required=True, help="channel name or ID, e.g. general")
    parser.add_argument("--after", type=day, help="only messages on or after this date (YYYY-MM-DD)")
    parser.add_argument("--before", type=day, help="only messages before this date (YYYY-MM-DD)")
    parser.add_argument("--all", action="store_true", help="every message in the channel")
    parser.add_argument("--keep-files", action="store_true", help="delete messages but leave their photos and files")
    parser.add_argument("--delete", action="store_true", help="actually delete, after asking you to confirm")
    args = parser.parse_args()
    if args.all == bool(args.after or args.before):
        parser.error("give --before and/or --after, or --all for the whole channel (not both)")
    sys.exit(run(app.client, args))


if __name__ == "__main__":
    main()
