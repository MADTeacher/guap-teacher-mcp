"""Fixture hygiene: keep personal data out of the test fixtures.

The repository is public, so nothing under tests/ may carry real
students' full names, student card numbers, profile ids, study groups
or personal call/meeting links. Values must stay synthetic while the
markup keeps the portal's shape. Every test scans every text file
under tests/ (including this one) line by line.
"""

import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

# The only person names allowed in fixtures (placeholder persons).
PLACEHOLDER_NAMES = frozenset(
    {
        "Иванов И. И.",
        "Петров П. П.",
        "Сидоров С. С.",
        "Кузнецов К. К.",
        "Смирнов С. С.",
        "Попов П. П.",
        "Васильев В. В.",
        "Фёдоров Ф. Ф.",
        "Соколов С. С.",
        "Лебедев Л. Л.",
        "Морозов М. М.",
        "Новиков Н. Н.",
    }
)

# Title-case Cyrillic runs that the person-name pattern catches although
# they are not real people: the canonical Russian placeholder full name
# used by test_discover.py (a file this task does not own), and the
# generic phrase describing the name shape itself.
NAME_PHRASE_ALLOWLIST = frozenset({"Иванов Иван Иванович", "Фамилия Имя Отчество"})

# Hosts the test files legitimately reference, each with a reason.
HOSTS_ALLOWLIST = {
    "pro.guap.ru",       # the portal itself
    "sso.guap.ru",       # the portal's SSO entry point
    "example.com",       # synthetic personal-call links
    "drive.google.com",  # generic external-file example (test_discover.py)
    "evil.example",      # attack example (F03/F02 tests) that must be refused
    # attack example impersonating the portal (F02 tests) that must be refused
    "pro.guap.ru.evil.example",
    # malformed-punycode link that must be skipped, not raise (task 20 tests)
    "xn--a.example",
}

# Invented profile ids in generic route-shape examples (route
# normalization tests in test_discover.py, a file this task does not
# own); they cannot be real portal profile ids.
GENERIC_PROFILE_IDS = frozenset({"123", "456"})

_CARD_NUMBER_RE = re.compile(r"\b[12]\d{3}/\d{3,}\b")
_PROFILE_ID_RE = re.compile(r"/inside/profile/(\d+)")
_SYNTHETIC_PROFILE_ID_RE = re.compile(r"9\d{5}")
_URL_HOST_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]+)")
_PERSON_NAME_RE = re.compile(r"[А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+")


def _scan():
    """Yield (relative path, line number, line text) for every file
    under tests/ (fixture files and this module itself)."""
    for path in sorted(TESTS_DIR.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(TESTS_DIR).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            yield rel, lineno, line


def _is_academic_year(token: str) -> bool:
    """Academic-year labels (YYYY/YYYY+1, e.g. semester names) are
    portal wording, not student data: the card-number shape also
    matches them, so they are skipped."""
    left, right = token.split("/")
    return right == str(int(left) + 1)


def test_no_student_card_numbers_in_fixtures() -> None:
    # Student card shape YYYY/serial («Номер студенческого билета»);
    # synthetic cards are 0000/0001-style and never match.
    bad = [
        f"{rel}:{lineno}"
        for rel, lineno, line in _scan()
        for match in _CARD_NUMBER_RE.finditer(line)
        if not _is_academic_year(match.group(0))
    ]
    assert bad == []


def test_profile_ids_in_fixtures_are_synthetic() -> None:
    # Real student profile ids identify people; synthetic ids look
    # like 9xxxxx (e.g. /inside/profile/900001).
    bad = []
    for rel, lineno, line in _scan():
        for match in _PROFILE_ID_RE.finditer(line):
            profile_id = match.group(1)
            if profile_id in GENERIC_PROFILE_IDS:
                continue
            if not _SYNTHETIC_PROFILE_ID_RE.fullmatch(profile_id):
                bad.append(f"{rel}:{lineno}")
    assert bad == []


def test_no_personal_links_or_real_emails_in_fixtures() -> None:
    # Personal call/meeting links and real mail boxes must not appear;
    # hosts are pinned to an explicit allowlist.
    bad_links = []
    bad_emails = []
    for rel, lineno, line in _scan():
        for match in _URL_HOST_RE.finditer(line):
            if match.group(1).lower() not in HOSTS_ALLOWLIST:
                bad_links.append(f"{rel}:{lineno} ({match.group(1)})")
        for match in _EMAIL_RE.finditer(line):
            if not match.group(1).lower().startswith("example."):
                bad_emails.append(f"{rel}:{lineno}")
    assert bad_links == []
    assert bad_emails == []


def test_only_placeholder_person_names_in_fixtures() -> None:
    # A three-word title-case Cyrillic run looks like
    # Фамилия Имя Отчество; only placeholders (and the commented
    # allowlist of non-person phrases) may match.
    allowed = PLACEHOLDER_NAMES | NAME_PHRASE_ALLOWLIST
    bad = [
        f"{rel}:{lineno}"
        for rel, lineno, line in _scan()
        for match in _PERSON_NAME_RE.finditer(line)
        if match.group(0) not in allowed
    ]
    assert bad == []
