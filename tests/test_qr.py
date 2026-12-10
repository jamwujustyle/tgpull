import asyncio
import io
import re
from datetime import datetime, timedelta, timezone

import pytest
from telethon.errors import PasswordHashInvalidError, SessionPasswordNeededError

from tgpull import tg
from tgpull.qr import QrScreen, qr_lines, qr_matrix

CELL = re.compile(r"\x1b\[(30|97);(40|107)m▀")
URL = "tg://login?token=AQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


def decode(lines: list[str]) -> list[list[bool]]:
    rows = []
    for line in lines:
        assert line.endswith("\x1b[0m")
        cells = CELL.findall(line)
        assert CELL.sub("", line) == "\x1b[0m"
        rows.append([fg == "30" for fg, _ in cells])
        rows.append([bg == "40" for _, bg in cells])
    return rows


def test_terminal_drawing_keeps_every_module():
    matrix = qr_matrix(URL)
    drawn = decode(qr_lines(URL))
    assert drawn[: len(matrix)] == matrix
    assert all(not dark for row in drawn[len(matrix):] for dark in row)


class TtyBuffer(io.StringIO):
    def isatty(self):
        return True


def test_redraw_replaces_the_previous_code():
    out = TtyBuffer()
    screen = QrScreen(out)
    screen.draw(URL)
    first = out.getvalue()
    assert not first.startswith("\x1b[") and "F\x1b[J" not in first
    screen.draw(URL)
    assert out.getvalue()[len(first):].startswith(f"\x1b[{screen.height}F\x1b[J")


class FakeQr:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.recreated = 0
        self.url = URL
        self.expires = datetime.now(timezone.utc) + timedelta(seconds=30)

    async def recreate(self):
        self.recreated += 1

    async def wait(self, timeout=None):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, qr, passwords=()):
        self.qr = qr
        self.passwords = list(passwords)
        self.tried = []

    async def qr_login(self):
        return self.qr

    async def sign_in(self, password):
        self.tried.append(password)
        if password != self.passwords[-1]:
            raise PasswordHashInvalidError(request=None)


class CountingScreen:
    def __init__(self):
        self.drawn = 0

    def draw(self, url):
        self.drawn += 1


def test_expired_code_is_replaced_until_scanned():
    qr = FakeQr([asyncio.TimeoutError(), asyncio.TimeoutError(), "user"])
    screen = CountingScreen()
    asyncio.run(tg.qr_sign_in(FakeClient(qr), screen))
    assert qr.recreated == 2
    assert screen.drawn == 3


def test_two_step_password_after_scan(capsys):
    qr = FakeQr([SessionPasswordNeededError(request=None)])
    client = FakeClient(qr, passwords=["right"])
    answers = iter(["wrong", "right"])
    asyncio.run(tg.qr_sign_in(client, CountingScreen(), ask=lambda: next(answers)))
    assert client.tried == ["wrong", "right"]
    assert "Wrong password" in capsys.readouterr().out


def test_wrong_password_three_times_stops():
    qr = FakeQr([SessionPasswordNeededError(request=None)])
    client = FakeClient(qr, passwords=["right"])
    with pytest.raises(tg.UserError, match="two-step"):
        asyncio.run(tg.qr_sign_in(client, CountingScreen(), ask=lambda: "wrong"))
    assert len(client.tried) == tg.PASSWORD_TRIES


def test_never_scanned_gives_up():
    qr = FakeQr([asyncio.TimeoutError()] * tg.QR_CODES)
    with pytest.raises(tg.UserError, match="not scanned in time"):
        asyncio.run(tg.qr_sign_in(FakeClient(qr), CountingScreen()))
    assert qr.recreated == tg.QR_CODES - 1
