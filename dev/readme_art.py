"""Draw the pictures of the README into docs/images/readme.

Usage: python dev/readme_art.py

All results come from runs/demo-2026-12-29/report.json. The same input gives the same bytes.
"""

import json
import math
from pathlib import Path

ROOT = Path(__file__).parents[1]
OUT = ROOT / "docs" / "images" / "readme"
REPORT = ROOT / "runs" / "demo-2026-12-29" / "report.json"

DARK, BORDER, PINK, YELLOW, MINT = "#141321", "#e4e2e2", "#fe428e", "#f8d847", "#a9fef7"
LIGHT, ORANGE, RED, PURPLE = "#f6a04d", "#e2683c", "#b0413e", "#6b2d5c"  # sky
FAR, NEAR, NIGHT = "#4a2545", "#2d1b3d", "#1c1230"  # ridges and trees
WHITE = "#ffffff"
FONT = "Segoe UI, Ubuntu, Helvetica, Arial, sans-serif"

# 5 x 7 letters. Each pair of hex digits is one row.
LETTERS = {
    "a": "00000E010F110F",
    "b": "10101E1111111E",
    "c": "00000E1110110E",
    "d": "01010F1111110F",
    "e": "00000E111F100E",
    "g": "00000F110F010E",
    "i": "04000C0404040E",
    "k": "10101214181412",
    "l": "0C04040404040E",
    "n": "00001E11111111",
    "o": "00000E1111110E",
    "p": "00001E111E1010",
    "r": "00001619101010",
    "s": "00000F100E011E",
    "t": "08081C08080906",
    "y": "000011110F010E",
    "8": "0E11110E11110E",
    "-": "0000000E000000",
    " ": "00000000000000",
}

# 8 x 8 icons of the result card and the fork of the changes card.
SMALL = {
    "ticket": "00FF81BD81FF0000",
    "calls": "7E818181 7E183000".replace(" ", ""),
    "repeat": "3C428501 80A1423C".replace(" ", ""),
    "check": "0103068CD8702000",
    "interval": "0081 8199FF998181".replace(" ", ""),
    "fork": "C3C366663C181818",
}

ICONS = {
    "example": "........PPP. ........PYP. .......PPPP. ......PP.... .OO..PP..... OOOOPP...... "
    "OOOOOOOOOOO. .OO.....OYO. ........OOO. ............ ............ ............",
    "built-with": "...PPPPPP... ...PYYPPP... ...PPPPPP... ...PPPPPP... ...PPPPPP... ............ "
    "OOOOO.RRRRR. OYYOO.RYYRR. OOOOO.RRRRR. OOOOO.RRRRR. OOOOO.RRRRR. ............",
    "install": ".....PP..... .....PP..... .....PP..... ..PPPPPPPP.. ...PPPPPP... ....PPPP.... "
    "OO...PP...OO OO........OO OOOOOOOOOOOO OYYOOOOOOYYO OOOOOOOOOOOO ............",
    "quickstart": "..PP........ ..PPPP...... ..PPPPPP.... ..PPYPPPPP.. ..PPYYPPPPPP ..PPYYYPPPPP "
    "..PPYYPPPPPP ..PPYPPPPP.. ..PPPPPP.... ..PPPP...... ..PP........ ............",
    "report": ".OOOOOOOO... .OOOOOOOOO.. .OYYYYYOOOO. .OOOOOOOOOO. .PPPPPPPPPPP .PYYYYYYYYPP "
    ".PPPPPPPPPPP .OOOOOOOOOO. .OYYYYYYOOO. .OOOOOOOOOO. .OOOOOOOOOO. ............",
    "limits": "............ .P...PP...P. PPP.PPPP.PPP PPP.PPPP.PPP OOOOOOOOOOOO PPP.PPPP.PPP "
    "PPP.PPPP.PPP OOOOOOOOOOOO PPP.PPPP.PPP PPP.PPPP.PPP PPP.PPPP.PPP ............",
    "development": "......PP..P. .....PP..PP. .....PP.PPPP .....PPPPPPP .....PPPPPP. ....OPPPP... "
    "...OOO...... ..OOO....... .OOO........ OYO......... OOO......... ............",
    "licence": ".OOOOOOOOO.. OYOOOOOOOYO. OOOPPPPPOOO. ..PPPPPPP... ..PYYYYPP... ..PPPPPPP... "
    "..PYYYYPP... ..PPPPPPP... .OOOOOOOOO.. OYOOOOOOOYO. .OOOOOOOOO.. ............",
}


def bits(code: str, width: int) -> list[tuple[int, int]]:
    rows = bytes.fromhex(code)
    return [(x, y) for y, row in enumerate(rows) for x in range(width) if row >> width - 1 - x & 1]


def rects(cells: dict[tuple[int, int], str], size: int, left: int = 0, top: int = 0) -> str:
    """Draw cells. Neighbours of one colour in a row become one rect."""
    parts = []
    todo = sorted(cells, key=lambda cell: (cell[1], cell[0]))
    i = 0
    while i < len(todo):
        x, y = todo[i]
        n = 1
        while i + n < len(todo) and todo[i + n] == (x + n, y) and cells[x + n, y] == cells[x, y]:
            n += 1
        parts.append(
            f'<rect x="{left + x * size}" y="{top + y * size}" width="{n * size}" '
            f'height="{size}" fill="{cells[x, y]}"/>'
        )
        i += n
    return '<g shape-rendering="crispEdges">' + "\n".join(parts) + "</g>\n"


def svg(width: int, height: int, title: str, desc: str, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img">\n'
        f"<title>{title}</title>\n<desc>{desc}</desc>\n{body}</svg>\n"
    )


# The banner


def lettering(text: str, size: int, top: int) -> str:
    left = (1280 - (len(text) * 6 - 1) * size) // 2
    letters = {(i * 6 + x, y) for i, c in enumerate(text) for x, y in bits(LETTERS[c], 5)}
    cells = {(x + 1, y + 1): NIGHT for x, y in letters} | {cell: WHITE for cell in letters}
    return rects(cells, size, left, top)


def pine(cells: dict, middle: int, top: int, bottom: int, half: int, colour: str) -> None:
    for y in range(top, bottom):
        down = (y - top) / (bottom - top)
        reach = round(half * down * 0.75 + (y - top) % 5 * half / 14)
        for x in range(middle - reach, middle + reach + 1):
            if 0 <= x < 160:
                cells[x, y] = colour


def hero() -> str:
    cells = {}
    bands = ((16, PURPLE), (24, RED), (30, ORANGE), (99, LIGHT))
    for y in range(60):
        for x in range(160):
            row = y + (x + y) % 2 if y > 20 else y
            cells[x, y] = next(colour for end, colour in bands if row < end)
            far = math.hypot(x - 112, y - 32)
            if far < 3.2:
                cells[x, y] = WHITE
            elif far < 4.6:
                cells[x, y] = YELLOW
            elif far < 6.5 or far < 8.5 and (x + y) % 2 == 0:
                cells[x, y] = LIGHT
    ridges = (
        (RED, 34, 3.2, 0.071, 0.4),
        (PURPLE, 38, 2.8, 0.093, 2.1),
        (FAR, 41, 2.0, 0.058, 4.4),
    )
    for colour, height, swing, speed, shift in ridges:
        for x in range(160):
            step = x // 2 * 2
            wave = math.sin(step * speed + shift) + 0.45 * math.sin(step * speed * 3.1 + shift)
            for y in range(round(height + swing * wave), 60):
                cells[x, y] = colour
    for y in range(41, 47):  # the lake
        reach = (17, 23, 27, 29, 27, 22)[y - 41]
        for x in range(96 - reach, 97 + reach):
            cells[x, y] = LIGHT if y % 2 and abs(x - 96 + y % 4 * 3) < reach - 8 else ORANGE
            if abs(x - 112) < 4 - (y % 2) * 2:
                cells[x, y] = YELLOW
    for x in range(160):
        step = x // 3 * 3
        for y in range(round(47.5 - 1.5 * math.sin(step * 0.045 + 1)), 60):
            cells[x, y] = NEAR
    for middle, top, half in ((27, 33, 4), (133, 34, 4)):
        pine(cells, middle, top, 49, half, NEAR)
    for middle, top, half in ((3, 6, 9), (12, 17, 8), (20, 28, 5)):
        pine(cells, middle, top, 60, half, NIGHT)
        pine(cells, 159 - middle, top + 2, 60, half, NIGHT)

    # The recorded run, and the replay that leaves it at one node.
    for x in range(30, 130):
        cells[x, 56] = MINT
    for i in range(7):
        cells[76 + i, 56 - i] = cells[77 + i, 56 - i] = PINK
    for x in range(82, 130):
        cells[x, 50] = PINK
    nodes = [(x, 56, MINT) for x in range(30, 129, 14)]
    nodes += [(88, 50, YELLOW), (102, 50, PINK), (116, 50, PINK), (130, 50, PINK)]
    for middle, y, colour in nodes:
        reach = 2 if colour == YELLOW else 1
        for dx in range(-reach, reach + 1):
            for dy in range(-reach, reach + 1):
                cells[middle + dx, y + dy] = colour
    body = rects(cells, 8)
    body += lettering("n8n-agent-backtest", 8, 56) + lettering(
        "replay recorded agent decisions", 4, 144
    )
    return svg(
        1280,
        480,
        "n8n-agent-backtest",
        "Pixel art. A sunset over mountains and a lake. A trail of light nodes, and a second trail "
        "that leaves it at one node. Text: n8n-agent-backtest, replay recorded agent decisions.",
        body,
    )


# The cards


def text(x: float, y: float, words: str, colour: str, size: int = 26, more: str = "") -> str:
    return f'<text x="{x}" y="{y}" fill="{colour}" font-size="{size}" {more}>{words}</text>\n'


MIDDLE = 'text-anchor="middle"'
BOLD = 'font-weight="600"'


def card(width: int, height: int, title: str, desc: str, body: str) -> str:
    frame = (
        f'<rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="9" fill="{DARK}" '
        f'stroke="{BORDER}" stroke-width="2"/>\n<g font-family="{FONT}">\n'
    )
    return svg(width, height, title, desc, frame + body + "</g>\n")


def ring(x: int, y: int, radius: int, share: float) -> str:
    length = 2 * math.pi * radius
    circle = f'<circle cx="{x}" cy="{y}" r="{radius}" fill="none" stroke-width="12"'
    return (
        f'{circle} stroke="{FAR}"/>\n{circle} stroke="{PINK}" '
        f'stroke-dasharray="{length * share:.2f} {length:.2f}" transform="rotate(-90 {x} {y})"/>\n'
    )


def icon(name: str, size: int, x: int, y: int) -> str:
    return rects(dict.fromkeys(bits(SMALL[name], 8), YELLOW), size, x, y)


def percent(share: float) -> str:
    return f"{share:.1%}"


def count(metric: dict) -> str:
    return f"{metric['count']} of {metric['total']}"


def between(metric: dict) -> str:
    return " to ".join(percent(end) for end in metric["interval"])


def name(model: str) -> str:
    """claude-haiku-5-5 becomes Haiku 5.5."""
    _, family, *version = model.split("-")
    return f"{family.capitalize()} {'.'.join(version)}"


def card_result(report: dict) -> str:
    side = report["grades"]["exact"]["candidate"]
    metric = side["metrics"]["step_agreement"]
    title = f"{name(report['run']['candidate']['model'])} against the record"
    rows = (
        ("ticket", "Tickets", str(side["executions"])),
        ("calls", "Recorded model calls", str(side["steps"])),
        ("repeat", "Repeats of each call", str(report["run"]["candidate"]["repeats"])),
        ("check", "Same decision", count(metric)),
        ("interval", "95% interval", between(metric)),
    )
    body = text(36, 62, title, PINK, 36, BOLD)
    for i, (symbol, label, value) in enumerate(rows):
        y = 126 + i * 52
        body += icon(symbol, 3, 36, y - 21)
        body += text(76, y, f"{label}:", MINT, 26, BOLD) + text(378, y, value, MINT, 26, BOLD)
    body += ring(704, 190, 74, metric["share"])
    body += text(704, 202, percent(metric["share"]), MINT, 36, f"{MIDDLE} {BOLD}")
    body += text(704, 312, "step agreement", MINT, 24, MIDDLE)
    facts = ", ".join(f"{label.lower()} {value}" for _, label, value in rows)
    return card(
        820, 380, title, f"{title}: {facts}, step agreement {percent(metric['share'])}.", body
    )


def card_metrics(report: dict) -> str:
    title = "Candidate and noise floor"
    sides = (("candidate", "candidate", PINK), ("baseline", "noise floor", YELLOW))
    metrics = ("step_agreement", "tool_match", "trajectory_agreement")

    def place(share: float) -> float:
        return round(296 + (share - 0.8) / 0.2 * 244, 1)

    body = text(36, 58, title, PINK, 34, BOLD)
    for x, (_, label, colour) in zip((512, 654), sides, strict=True):
        body += f'<circle cx="{x}" cy="50" r="8" fill="{colour}"/>\n' + text(
            x + 14, 58, label, MINT, 24
        )
    facts = []
    for i, key in enumerate(metrics):
        y = 108 + i * 84
        label = key.replace("_", " ").capitalize()
        body += text(36, y + 25, label, MINT, 24, BOLD)
        for j, (side, words, colour) in enumerate(sides):
            metric = report["grades"]["exact"][side]["metrics"][key]
            row = y + j * 34
            low, high = metric["interval"]
            body += (
                f'<rect x="286" y="{row - 9}" width="264" height="18" rx="9" fill="{FAR}"/>\n'
                f'<line x1="{place(low)}" y1="{row}" x2="{place(high)}" y2="{row}" '
                f'stroke="{colour}" stroke-width="4"/>\n'
                f'<circle cx="{place(metric["share"])}" cy="{row}" r="8" fill="{colour}"/>\n'
            )
            body += text(566, row + 8, percent(metric["share"]), colour, 24, BOLD)
            body += text(658, row + 8, count(metric), MINT, 24)
            facts.append(
                f"{label} {words} {count(metric)} ({percent(metric['share'])}, "
                f"95% interval {between(metric)})"
            )
    for share in (0.8, 0.9, 1.0):
        x = place(share)
        body += f'<line x1="{x}" y1="326" x2="{x}" y2="336" stroke="{MINT}" stroke-width="2"/>\n'
        body += text(x, 362, f"{share:.0%}", MINT, 24, MIDDLE)
    return card(820, 380, title, f"{title}: {'; '.join(facts)}.", body)


def card_changes(report: dict) -> str:
    both = report["grades"]["exact"]
    metric = both["candidate"]["metrics"]["step_agreement"]
    changed = len(report["changed_steps"])
    body, facts = "", []
    for x, side in ((166, "candidate"), (834, "baseline")):
        price = f"{both[side]['cost']['price']:.2f} {report['currency']}"
        model, calls = name(report["run"][side]["model"]), f"{both[side]['answers']} calls"
        body += text(x, 142, price, PINK, 54, f"{MIDDLE} {BOLD}")
        body += text(x, 200, model, PINK, 28, MIDDLE) + text(x, 244, calls, MINT, 24, MIDDLE)
        facts.append(f"{model}: {price} for {calls}")
    for x in (333, 667):
        body += f'<line x1="{x}" y1="40" x2="{x}" y2="280" stroke="{BORDER}" stroke-width="2"/>\n'
    body += ring(500, 150, 58, changed / metric["total"])
    body += icon("fork", 5, 480, 42)
    body += text(500, 167, str(changed), YELLOW, 48, f"{MIDDLE} {BOLD}")
    body += text(500, 246, "changed decisions", YELLOW, 28, f"{MIDDLE} {BOLD}")
    body += text(500, 284, f"of {metric['total']}", MINT, 24, MIDDLE)
    title = "Changed decisions and cost"
    desc = f"{title}: {changed} of {metric['total']} decisions changed. {'. '.join(facts)}."
    return card(1000, 320, title, desc, body)


def section_icon(key: str) -> str:
    colours = {"P": PINK, "O": ORANGE, "Y": YELLOW, "R": RED}
    cells = {
        (x, y): colours[c]
        for y, row in enumerate(ICONS[key].split())
        for x, c in enumerate(row)
        if c != "."
    }
    return svg(64, 64, key, f"Pixel icon of the section {key}.", rects(cells, 5, 2, 4))


def build() -> dict[str, str]:
    report = json.loads(REPORT.read_text("utf-8"))
    pictures = {
        "hero.svg": hero(),
        "card-result.svg": card_result(report),
        "card-metrics.svg": card_metrics(report),
        "card-changes.svg": card_changes(report),
    }
    return pictures | {f"icon-{key}.svg": section_icon(key) for key in ICONS}


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for file, content in build().items():
        (OUT / file).write_text(content, "utf-8", newline="\n")
        print(OUT / file)
