# Remind

Reminders that wait for a date, a downloaded file, or both. They show as Windows notifications, and AI apps can read and add them over MCP.

Windows only. Needs [uv](https://docs.astral.sh/uv/).

## Use it

```powershell
uv run remind.py add "call the bank" --days 3
uv run remind.py add "import my export" --file "takeout-*.zip"
uv run remind.py              # list what is unfinished
uv run remind.py done 3
uv run remind.py test         # show a test notification
```

- Everything that is due is grouped into one notification a day. An unfinished reminder comes back every 2 days; change that with `--every`.
- `--file` also notifies you when a matching file lands in Downloads or one of its subfolders. To watch other folders, list them in the `REMIND_FOLDERS` environment variable, separated by `;`.

Reminders are stored in `reminders.db` in this folder. Nothing is sent anywhere.

## Show notifications automatically

Run this once from this folder. It checks every 15 minutes while you are signed in.

```powershell
uv sync
$action = New-ScheduledTaskAction -Execute "$PWD\.venv\Scripts\pythonw.exe" -Argument "`"$PWD\remind.py`" check" -WorkingDirectory "$PWD"
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName "Reminders" -Action $action -Trigger $trigger
```

To remove it: `Unregister-ScheduledTask -TaskName "Reminders"`

## Connect your AI

```powershell
claude mcp add remind --scope user -- uv run --directory "$PWD" remind.py serve
```

Other MCP apps: command `uv`, arguments `run --directory <this folder> remind.py serve`. An app you connect can read every reminder and its notes.

## Tests

```powershell
uv run python -m unittest
```

## Licence

MIT
