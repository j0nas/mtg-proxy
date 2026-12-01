"""What the operator reads at the terminal while a sheet is cut: a headline for the job, a line per
step, warnings, and on a failure what happened and what to do, in plain words. The readings, positions
and settings behind each line go to the session log (``output/cut/*.session.jsonl``), and with
``cut --verbose`` to the terminal too, dimmed under the line they explain."""

from __future__ import annotations

from pathlib import Path

import click

verbose = False


def headline(text: str, detail: str | None = None) -> None:
    click.secho(text, bold=True)
    _detail(detail)


def line(text: str, *, warn: bool = False, detail: str | None = None) -> None:
    """One step, or with ``warn`` something the operator may want to act on."""
    if warn:
        click.secho(f"  ! {text}", fg="yellow")
    else:
        click.echo(f"  {text}")
    _detail(detail)


def done(text: str, detail: str | None = None) -> None:
    click.secho(f"✓ {text}", fg="green", bold=True)
    _detail(detail)


def failed(text: str, detail: str | None = None, log: Path | None = None) -> None:
    """A stop: its first line is what happened, the lines after it what to do."""
    head, *rest = text.split("\n")
    click.secho(f"✗ {head}", fg="red", bold=True, err=True)
    for r in rest:
        click.echo(f"  {r}", err=True)
    _detail(detail, err=True)
    if log is not None:
        click.secho(f"  Log: {log}", dim=True, err=True)


def detail(text: str) -> None:
    """A line for ``--verbose`` alone."""
    _detail(text)


def _detail(detail: str | None, err: bool = False) -> None:
    if detail and verbose:
        for d in detail.split("\n"):
            click.secho(f"      {d}", dim=True, err=err)
