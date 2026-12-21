"""Reminders that wait for a date, a downloaded file, or both. Run `remind --help`."""
import argparse
import os
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
DB = Path(os.environ.get("REMIND_DB", HERE / "reminders.db"))
DOWNLOADS = Path.home() / "Downloads"
# More folders to watch for downloads, separated by ; on Windows.
OTHER_FOLDERS = [Path(p) for p in os.environ.get("REMIND_FOLDERS", "").split(os.pathsep) if p]

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', pattern TEXT, next_step TEXT,
  created TEXT NOT NULL, due TEXT NOT NULL, every INTEGER NOT NULL, arrived TEXT, done TEXT
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""

POPUP = """
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType=WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:REMIND_XML)
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)
$notifier.Show($toast)
Write-Output $notifier.Setting
"""


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def popup(title, lines):
    """Show a Windows notification that stays up until dismissed. Return Windows' notification setting."""
    text = "".join(f"<text>{escape(line)}</text>" for line in [title, "\n".join(lines)])
    xml = (f'<toast scenario="reminder"><visual><binding template="ToastGeneric">{text}</binding></visual>'
           '<actions><action activationType="system" arguments="dismiss" content="OK"/></actions></toast>')
    run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", POPUP],
                         env=os.environ | {"REMIND_XML": xml}, capture_output=True, text=True, timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode:
        raise RuntimeError(run.stderr.strip()[:500])
    return run.stdout.strip()


def add(db, text, notes="", pattern=None, days=1, every=2):
    if not text.strip():
        raise ValueError("text must not be empty")
    if pattern and ("/" in pattern or "\\" in pattern):
        raise ValueError("pattern is a file name such as takeout-*.zip, not a path")
    due = date.today() + timedelta(days=max(0, days))
    with db:
        return db.execute("INSERT INTO reminders (text, notes, pattern, created, due, every) VALUES (?,?,?,?,?,?)",
                          (text.strip(), notes.strip(), pattern, datetime.now().isoformat(timespec="seconds"),
                           due.isoformat(), max(1, every))).lastrowid


def finish(db, number):
    with db:
        return db.execute("UPDATE reminders SET done=? WHERE id=? AND done IS NULL",
                          (date.today().isoformat(), number)).rowcount == 1


def waiting(db):
    return db.execute("SELECT * FROM reminders WHERE done IS NULL ORDER BY arrived IS NULL, id").fetchall()


def download_folders():
    """Downloads, its subfolders (the download manager sorts files into them by type), and any others."""
    folders = [DOWNLOADS, *OTHER_FOLDERS]
    if DOWNLOADS.is_dir():
        folders += [path for path in DOWNLOADS.iterdir() if path.is_dir()]
    return [path for path in folders if path.is_dir()]


def arrived_file(row):
    """Find a finished download that matches. A few days' grace covers files saved before the reminder was made."""
    since = datetime.fromisoformat(row["created"]).timestamp() - 3 * 86400
    for path in (match for folder in download_folders() for match in folder.glob(row["pattern"])):
        try:
            # A zip that is still downloading cannot be opened as a zip yet.
            if path.is_file() and path.stat().st_mtime > since and (path.suffix.lower() != ".zip" or zipfile.is_zipfile(path)):
                return path.name
        except OSError:
            continue
    return None


def check(db, show=popup):
    """Announce new files at once. Group everything else that is due into one popup a day."""
    for row in waiting(db):
        if row["pattern"] and not row["arrived"] and (name := arrived_file(row)):
            show("It arrived: " + name, [row["text"], row["next_step"] or "Type remind in a terminal to see your list."])
            with db:
                db.execute("UPDATE reminders SET arrived=? WHERE id=?", (name, row["id"]))
    today = date.today().isoformat()
    last = db.execute("SELECT value FROM state WHERE key='last_daily'").fetchone()
    due = [row for row in waiting(db) if row["due"] <= today]
    if not due or (last and last["value"] == today):
        return
    lines = [("Ready: " if row["arrived"] else "") + row["text"] for row in due[:3]]
    if len(due) > 3:
        lines.append(f"and {len(due) - 3} more. Type remind to see all.")
    show(f"{len(due)} unfinished thing{'s' * (len(due) > 1)}", lines)
    with db:
        db.execute("INSERT OR REPLACE INTO state VALUES ('last_daily', ?)", (today,))
        for row in due:
            db.execute("UPDATE reminders SET due=? WHERE id=?",
                       ((date.today() + timedelta(days=row["every"])).isoformat(), row["id"]))


def describe(row):
    status = f"arrived: {row['arrived']}" if row["arrived"] else f"waiting for {row['pattern']}" if row["pattern"] else "to do"
    return {"id": row["id"], "text": row["text"], "status": status, "next_popup": row["due"], "notes": row["notes"]}


def serve():
    from mcp.server.mcpserver import MCPServer
    server = MCPServer("remind", instructions=(
        "The user's list of unfinished things, shown as Windows popups. When the user puts something off or is waiting "
        "for something, add a reminder and tell them. Write notes so a new chat with no memory of this one can finish "
        "the job. When the user asks what is left or says to check their reminders, call list_reminders."))

    add_tools(server)
    server.run()


def add_tools(server):
    """Register the reminder tools. The saves server also calls this, so Open WebUI needs only one connection."""
    @server.tool()
    def list_reminders() -> list[dict]:
        """List unfinished reminders, with notes on how to finish each one."""
        with closing(connect()) as db:
            return [describe(row) for row in waiting(db)]

    @server.tool()
    def add_reminder(text: str, notes: str = "", file_pattern: str | None = None, days_until_first: int = 1, repeat_days: int = 2) -> str:
        """Add a reminder. file_pattern (such as takeout-*.zip) also triggers a popup when a matching file lands in Downloads."""
        with closing(connect()) as db:
            return f"Added reminder {add(db, text, notes, file_pattern, days_until_first, repeat_days)}"

    @server.tool()
    def finish_reminder(reminder_id: int) -> str:
        """Mark a reminder as done. Only use it when the work is finished or the user says to drop it."""
        with closing(connect()) as db:
            return "Done" if finish(db, reminder_id) else f"No unfinished reminder has the id {reminder_id}"


def main():
    parser = argparse.ArgumentParser(prog="remind", description="With no command, show what is unfinished.")
    commands = parser.add_subparsers(dest="command")
    sub = commands.add_parser("add", help='for example: remind add "call the bank" --days 3')
    sub.add_argument("text", nargs="+")
    sub.add_argument("--days", type=int, default=1, help="days until the first popup (default 1)")
    sub.add_argument("--every", type=int, default=2, help="days between popups after that (default 2)")
    sub.add_argument("--file", help="also pop up when this file lands in Downloads, such as takeout-*.zip")
    sub.add_argument("--notes", default="")
    commands.add_parser("done", help="for example: remind done 3").add_argument("number", type=int)
    commands.add_parser("check", help="show popups that are due (run by Windows)")
    commands.add_parser("test", help="show a test popup")
    commands.add_parser("serve", help="run the MCP server for AI apps")
    args = parser.parse_args()
    if args.command == "serve":
        return serve()
    with closing(connect()) as db:
        if args.command == "add":
            print(f"Added reminder {add(db, ' '.join(args.text), args.notes, args.file, args.days, args.every)}")
        elif args.command == "done":
            print("Done." if finish(db, args.number) else "No unfinished reminder has that number.")
        elif args.command == "check":
            check(db)
        elif args.command == "test":
            print("Windows notifications:", popup("Reminders work", ["This is a test."]))
        else:
            rows = [describe(row) for row in waiting(db)]
            for row in rows:
                print(f"{row['id']:>3}  {row['text']}\n     {row['status']}")
            print('\nFinish one with: remind done NUMBER' if rows else "Nothing unfinished.")


if __name__ == "__main__":
    if sys.stdout is None:  # Started with pythonw, which has no console.
        sys.stdout = sys.stderr = open(HERE / "remind.log", "w", encoding="utf-8", buffering=1)
    main()
