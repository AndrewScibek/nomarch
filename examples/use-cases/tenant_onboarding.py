"""One user opens two workspaces. Run via simulate.py tenant-onboarding."""

from contextlib import closing
import sqlite3
import uuid

from report import report


def owns_workspace(db, workspace, user):
    row = db.execute(
        "SELECT role FROM members WHERE workspace = ? AND user = ?", (workspace, user)
    ).fetchone()
    return row == ("owner",)


def exercise_signup(base_url, labels=None):
    attempts = {"studio": str(uuid.uuid4()), "garden": str(uuid.uuid4())}

    def check_in(service, workspace):
        report(base_url, "tenant-onboarding", service, [attempts[workspace]])

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE workspaces (name TEXT PRIMARY KEY, version INTEGER);
            CREATE TABLE members (workspace TEXT, user TEXT, role TEXT, PRIMARY KEY (workspace, user));
        """)
        for workspace in attempts:
            with db:
                db.execute("INSERT INTO workspaces VALUES (?, 0)", (workspace,))
            check_in("workspace-created", workspace)
            with db:
                db.execute("UPDATE workspaces SET version = 1 WHERE name = ?", (workspace,))
            check_in("schema-ready", workspace)
            check_in("welcome-email", workspace)

        # The identity worker grants the correct role in Studio, but only
        # a viewer role in Garden. Both workspaces have the same user.
        with db:
            db.executemany("INSERT INTO members VALUES (?, ?, ?)", [
                ("studio", "alex", "owner"), ("garden", "alex", "viewer"),
            ])
        for workspace in ("studio", "studio", "garden"):
            if owns_workspace(db, workspace, "alex"):
                check_in("owner-access", workspace)
        if labels is not None:
            for workspace, role in db.execute("SELECT workspace, role FROM members WHERE user = 'alex'"):
                labels[attempts[workspace]] = f"{workspace.title()} · {role}"

    return attempts["studio"], attempts["garden"]
