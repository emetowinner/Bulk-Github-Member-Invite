from __future__ import annotations
import csv
import io
import re
from dataclasses import dataclass, field
from typing import List, Set, Dict

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def parse_emails(file_bytes: bytes) -> List[str]:
    """Parse a CSV (any column order) and extract valid unique emails preserving input order.

    Accepts either headerless or header CSV. If a header row contains 'email', only that
    column is used. Otherwise every cell is inspected for possible emails.
    """
    text = file_bytes.decode('utf-8', errors='ignore')
    reader = csv.reader(io.StringIO(text))
    emails: List[str] = []
    seen: Set[str] = set()
    header = None
    try:
        first = next(reader)
    except StopIteration:
        return []
    # detect header
    possible_header = [c.strip().lower() for c in first]
    email_col_index = None
    if any('email' == c for c in possible_header):
        email_col_index = possible_header.index('email')
        header = first
    else:
        # treat first row as data
        for cell in first:
            _maybe_add_email(cell, emails, seen)

    for row in reader:
        if email_col_index is not None:
            if email_col_index < len(row):
                _maybe_add_email(row[email_col_index], emails, seen)
        else:
            for cell in row:
                _maybe_add_email(cell, emails, seen)
    return emails


def _maybe_add_email(value: str, emails: List[str], seen: Set[str]):
    v = value.strip()
    if not v:
        return
    if EMAIL_RE.match(v) and v.lower() not in seen:
        emails.append(v)
        seen.add(v.lower())


@dataclass
class InviteResult:
    email: str
    status: str  # pending, invited, failed
    message: str = ''


@dataclass
class Job:
    id: str
    org: str
    team_slug: str | None
    emails: List[str]
    processed: int = 0
    successful: int = 0
    failed: int = 0
    results: List[InviteResult] = field(default_factory=list)
    done: bool = False
    error: str | None = None
