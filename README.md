<h1 align="center"><img src="docs/banner.png" alt="Trash Bot: react with an emoji, and the message and its whole thread are gone. A wastebasket with big eyes says: It looks like you posted that in the wrong channel. Want me to throw it away?" width="100%"></h1>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1f7a78" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-1f7a78" alt="Python 3.9 or newer">
  <img src="https://img.shields.io/badge/docker-ready-1f7a78" alt="Runs in Docker">
</p>

A small Slack bot for cleaning up channels. You run it yourself, on any computer
that stays on.

<p align="center"><img src="docs/demo.gif" alt="Someone posts in the wrong channel. A wastebasket reaction is added, and the message and its four replies disappear." width="760"></p>

- **One reaction deletes a whole thread.** React to a reply instead, and only
  that reply goes.
- **Any emoji can be the trigger**, including your workspace's custom ones.
- **`/trash-range` clears out a date range**, with a preview and a confirm button.
- **It catches up.** Reactions added while it was off are handled when it's back.
- **Admins only by default**, and every delete is logged.
- **Your tokens stay on your machine.** It only makes outgoing connections to
  Slack, so there's no public address or open port to set up.

> [!CAUTION]
> **Deletes are permanent.** Slack has no way to restore deleted messages. That's
> why the bot starts in **preview mode**: it logs what it would delete, and
> deletes nothing until you turn deleting on. If your organization has to keep
> records, check that you're allowed to delete messages first.

**[Setup](#setup)** · **[Settings](#settings)** · **[/trash-range](#clearing-a-date-range-trash-range)** · **[Day to day](#running-it-day-to-day)** · **[Windows without Docker](#windows-without-docker)**

## Setup

You need to be a **Workspace Owner or Admin**. Messages are deleted with your
permissions, and only Owners and Admins can delete other people's messages.

### 1. Create the Slack app

**[Create the app in Slack](https://api.slack.com/apps?new_app=1&manifest_yaml=display_information%3A%0A%20%20name%3A%20Trash%20Bot%0A%20%20description%3A%20%22React%20with%20an%20emoji%20to%20delete%20a%20message%20and%20its%20whole%20thread.%22%0Afeatures%3A%0A%20%20bot_user%3A%0A%20%20%20%20display_name%3A%20Trash%20Bot%0A%20%20%20%20always_online%3A%20true%0A%20%20slash_commands%3A%0A%20%20%20%20-%20command%3A%20%2Ftrash-range%0A%20%20%20%20%20%20description%3A%20%22Delete%20messages%20from%20a%20date%20range%20in%20this%20channel%20%28preview%20first%29%22%0A%20%20%20%20%20%20usage_hint%3A%20%222024-01-01%202024-12-31%20%20%20or%3A%20before%202023-01-01%20%20%20or%3A%20all%22%0A%20%20%20%20%20%20should_escape%3A%20false%0Aoauth_config%3A%0A%20%20scopes%3A%0A%20%20%20%20user%3A%0A%20%20%20%20%20%20-%20chat%3Awrite%0A%20%20%20%20%20%20-%20search%3Aread%0A%20%20%20%20%20%20-%20files%3Awrite%0A%20%20%20%20bot%3A%0A%20%20%20%20%20%20-%20reactions%3Aread%0A%20%20%20%20%20%20-%20channels%3Ahistory%0A%20%20%20%20%20%20-%20groups%3Ahistory%0A%20%20%20%20%20%20-%20mpim%3Ahistory%0A%20%20%20%20%20%20-%20channels%3Aread%0A%20%20%20%20%20%20-%20groups%3Aread%0A%20%20%20%20%20%20-%20mpim%3Aread%0A%20%20%20%20%20%20-%20commands%0A%20%20%20%20%20%20-%20users%3Aread%0A%20%20%20%20%20%20-%20chat%3Awrite%0Asettings%3A%0A%20%20event_subscriptions%3A%0A%20%20%20%20bot_events%3A%0A%20%20%20%20%20%20-%20reaction_added%0A%20%20interactivity%3A%0A%20%20%20%20is_enabled%3A%20true%0A%20%20org_deploy_enabled%3A%20false%0A%20%20socket_mode_enabled%3A%20true%0A%20%20token_rotation_enabled%3A%20false%0A)**, pick your workspace and click through
to **Create**. The link carries the settings from `manifest.yml`. If they don't
show up, go to <https://api.slack.com/apps> → **Create New App** → **Paste a
manifest** and paste in that file.

Slack shows two yellow notices here, and both are expected. "Created by a 3rd
party" means the settings came from this project; you can read them right there.
"Socket Mode requires additional setup" is the `xapp-` token in the next step.

<img src="docs/icon.png" alt="Trash Bot icon: a wire wastebasket with big eyes and eyebrows" width="72" align="right">

To give the bot its face, upload [`docs/icon.png`](docs/icon.png) under
**Basic Information → Display Information**.

### 2. Get the three tokens

1. **Basic Information → App-Level Tokens → Generate Token and Scopes.** Give it
   any name, add the `connections:write` scope and generate it. This is the
   `xapp-` token.
2. **Install App → Install to Workspace.**
3. **OAuth & Permissions** now shows the other two: the **Bot User OAuth Token**
   (`xoxb-`) and the **User OAuth Token** (`xoxp-`).

Also check **Workspace settings → Settings & permissions → Message editing &
deletion** in Slack: Owners and Admins must be allowed to delete messages.

### 3. Download two files and add your tokens

With [Docker](https://docs.docker.com/get-started/get-docker/) installed, make a
folder for the bot, open a terminal in it and run these. In Windows PowerShell,
type `curl.exe` instead of `curl`. No Docker? See
[Windows without Docker](#windows-without-docker).

```bash
curl -O https://raw.githubusercontent.com/derptoolsmidland/slack-trash-bot/main/compose.yaml
```

```bash
curl -o .env https://raw.githubusercontent.com/derptoolsmidland/slack-trash-bot/main/.env.example
```

Open `.env` and paste in the three tokens. The other defaults are fine to start
with; see [Settings](#settings) to pick your own emoji.

> [!WARNING]
> Keep `.env` private. The `xoxp-` token can delete any message in the workspace.

### 4. Start it

From the same folder:

```bash
docker compose up -d
```

```bash
docker compose logs -f
```

You should see `Deleting as <your name>`, a preview mode notice and "Bolt app is
running". It restarts by itself after a crash or a reboot, as long as Docker
starts at boot.

### 5. Invite it to channels

It only works in channels it's in, so leave it out of any where you don't want
this. In each channel you do want, type:

```
/invite @Trash Bot
```

You should be a member of those channels too, or Slack may refuse the deletes.

### 6. Preview, then turn deleting on

> [!IMPORTANT]
> Don't skip this one, especially in an old workspace.

The bot catches up on reactions it missed, **however old they are**. Once
deleting is on, it deletes every message in its channels that already has your
emoji on it, including ones people reacted to years ago for other reasons, and
their whole threads. See what that would be:

```bash
docker compose run --rm trash-bot python trash_bot.py --preview
```

This lists each message with its date, channel, first words and a link. Remove
the emoji from anything you want to keep. When the list looks right, set
`DELETE_ENABLED=true` in `.env` and apply it:

```bash
docker compose up -d
```

Later on, check the preview again **before** you invite the bot to another
channel, change the emoji or open up `TRASH_ACCESS`. Each of those can make old
reactions count.

## Settings

These go in `.env`. Restart the bot after changing them.

| Setting | Default | What it does |
|---|---|---|
| `DELETE_ENABLED` | `false` | Nothing is deleted until this is `true`. |
| `TRASH_EMOJIS` | `wastebasket` | The emoji that triggers a delete. |
| `TRASH_ACCESS` | `admins` | Whose reactions delete: `admins` or `everyone`. |
| `TRASH_RANGE_ACCESS` | `admins` | Who can use `/trash-range`: `admins` or `everyone`. |
| `TIMEZONE` | `UTC` | Docker only. Where `/trash-range` dates start at midnight. |
| `CATCH_UP_EVERY_MINUTES` | `30` | How often to look for missed reactions. |

**Choosing the emoji:** any emoji works, including your workspace's custom ones.
Use its name, which Slack shows when you hover over it: `TRASH_EMOJIS=yeet`. For
more than one, use commas: `TRASH_EMOJIS=wastebasket,yeet`. Pick one that nobody
uses for anything else, so not 👍. A few emoji have two names; if yours doesn't
trigger, react with it in preview mode and the log shows the name to use.

**`TRASH_ACCESS=everyone`** lets anyone in a channel delete anyone else's
messages there. That can suit a small team that trusts each other.

## Clearing a date range: /trash-range

In any channel the bot is in, type one of:

```
/trash-range 2024-01-01 2024-12-31
/trash-range before 2023-01-01
/trash-range after 2024-06-01
/trash-range all
```

The first form includes both dates. The bot replies with a preview only you can
see: how many messages and files, a sample, and how long it will take. Nothing
is deleted until you click **Delete** and confirm.

<p align="center"><img src="docs/trash-range.png" alt="The bot's reply to /trash-range: 157 messages counting thread replies, plus 2 files, with a sample of the oldest and newest, a red Delete button and a Cancel button." width="620"></p>

Everything in the range goes, including join notices, whole threads, and attached
photos and files. A file that was also shared in another channel disappears from
there too. Add `keep-files` to leave files alone.

### The same thing from the command line

```bash
docker compose exec trash-bot python bulk_delete.py --channel general --before 2022-01-01
```

This **only previews**, and saves the full list as a spreadsheet, unless you add
`--delete`. Even then it asks you to type `DELETE` first.

- `--before 2022-01-01`: messages posted before that date
- `--after 2019-01-01`: messages posted on or after that date (combine with
  `--before` for a range)
- `--all`: every message in the channel
- `--keep-files`: delete the messages but leave their photos and files

Press Ctrl+C to stop; run the same command later to pick up where it left off.

## Running it day to day

- **Run only one copy.** Slack splits events between copies. When you move the
  bot to another machine, stop the old one first.
- **After editing `.env`:** `docker compose up -d`.
- **Updating:** `docker compose pull`, then `docker compose up -d`. This follows the
  1.x versions; see [Releases](https://github.com/derptoolsmidland/slack-trash-bot/releases)
  for what changed.
- **Changing the code:** download the project, follow the note in `compose.yaml` to
  build it yourself, then run `docker compose up -d --build`.
- **Delete history:** `trash_bot.log` records who triggered each delete, where,
  and how many messages. It's kept in a Docker volume along with the previews, so
  updating doesn't lose it. To copy it out:
  `docker compose cp trash-bot:/data/trash_bot.log .`
- **Stop it:** `docker compose down`. Adding `-v` also erases the delete history.
- **Missed reactions:** ones added while the bot was off are picked up when it
  starts, and every 30 minutes after that.
- **Speed:** Slack allows about 50 deletes a minute, so long threads and big
  cleanups take a while. The bot slows itself down automatically.
- **When `manifest.yml` changes:** open the app at <https://api.slack.com/apps>,
  paste the new file into **App Manifest**, save, then go to **Install App** and
  click **Reinstall to Workspace**.

## Windows without Docker

Install [Python](https://www.python.org/downloads/) 3.9 or newer.
[Download the project](https://github.com/derptoolsmidland/slack-trash-bot/releases/latest)
and unzip it. In that folder, copy `.env.example` to `.env`, paste in your tokens
and run:

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\pip install -r requirements.txt
```

```powershell
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1
```

The last one starts the bot hidden, now and whenever you log on to Windows. Sleep
and a locked screen are fine, but signing out stops it. The log and previews are
saved in this folder, and dates use the PC's clock.

- Preview: `.venv\Scripts\python trash_bot.py --preview`
- Bulk cleanup: `.venv\Scripts\python bulk_delete.py --channel general --before 2022-01-01`
- Stop: `Stop-ScheduledTask -TaskName 'Trash Bot (Slack)'`
- Start: `Start-ScheduledTask -TaskName 'Trash Bot (Slack)'`
- After editing `.env` or the code: stop it, then start it.
- Remove it from startup: `.\uninstall-autostart.ps1`

## Tests

These use a fake Slack, so they need no tokens and delete nothing:

```bash
python -m unittest
```

## License

[MIT](LICENSE). The pictures here are illustrations with made-up messages. This
project isn't made by or connected with Slack.
