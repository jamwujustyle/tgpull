import sys

import qrcode

RESET = "\x1b[0m"
FOREGROUND = {True: "30", False: "97"}
BACKGROUND = {True: "40", False: "107"}

SCAN_HELP = [
    "Scan this with Telegram on your phone: Settings → Devices → Link Desktop Device.",
    "The code changes every 30 seconds or so. Ctrl+C stops.",
]


def qr_matrix(text: str, border: int = 2) -> list[list[bool]]:
    code = qrcode.QRCode(border=border, error_correction=qrcode.constants.ERROR_CORRECT_L)
    code.add_data(text)
    code.make(fit=True)
    return code.get_matrix()


def qr_lines(text: str) -> list[str]:
    """Draw dark modules on white with explicit colors, so the code scans on dark terminal themes too."""
    matrix = qr_matrix(text)
    if len(matrix) % 2:
        matrix.append([False] * len(matrix[0]))
    lines = []
    for top, bottom in zip(matrix[0::2], matrix[1::2]):
        cells = "".join(f"\x1b[{FOREGROUND[t]};{BACKGROUND[b]}m▀" for t, b in zip(top, bottom))
        lines.append(cells + RESET)
    return lines


class QrScreen:
    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.height = 0

    def draw(self, url: str) -> None:
        lines = ["", *qr_lines(url), "", *SCAN_HELP]
        if self.height and self.out.isatty():
            self.out.write(f"\x1b[{self.height}F\x1b[J")
        self.out.write("\n".join(lines) + "\n")
        self.out.flush()
        self.height = len(lines)
