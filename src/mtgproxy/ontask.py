"""Work that only finishes at the Cameo with Jonas there: one Markdown file per task in
``docs/on-the-machine/``. The file's ``# `` title is the task's name; deleting the file closes it."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .paths import ROOT

DIR = ROOT / "docs" / "on-the-machine"


@dataclass(frozen=True)
class Task:
    path: Path
    title: str

    @property
    def menu_title(self) -> str:
        return f"Start: {self.title}"

    @property
    def prompt(self) -> str:
        return f"Read docs/on-the-machine/{self.path.name} and work through it with me. I'm at the Cameo."


def pending(folder: Path | None = None) -> list[Task]:
    """The tasks waiting, by file name; a missing or empty folder has none."""
    folder = DIR if folder is None else folder
    if not folder.is_dir():
        return []
    tasks = []
    for path in sorted(folder.glob("*.md")):
        title = next(
            (line[2:].strip() for line in path.read_text().splitlines() if line.startswith("# ")), ""
        )
        tasks.append(Task(path, title or path.stem.replace("-", " ").capitalize()))
    return tasks


def reminder(tasks: list[Task]) -> str | None:
    if not tasks:
        return None
    return "\n".join(
        f"Waiting for a run at the Cameo: {t.title}. Pick '{t.menu_title}' in the main menu to begin it."
        for t in tasks
    )


def launch(task: Task, echo) -> None:
    """Run Claude Code in the repo root on the task, attached to the terminal; when it exits the
    caller carries on. Without ``claude`` on PATH, say the command to run instead."""
    exe = shutil.which("claude")
    if exe is None:
        quoted = "'" + task.prompt.replace("'", "'\\''") + "'"
        echo(f"claude isn't on PATH. Run this in {ROOT}:\n  claude {quoted}")
        return
    subprocess.run([exe, task.prompt], cwd=ROOT, check=False)
