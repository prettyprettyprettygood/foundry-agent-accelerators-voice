"""Draws the pictures in the docs: `python docs/diagrams/draw.py` writes each one for light and for dark pages.

They are drawn by code, so a changed word doesn't need a drawing program and both themes stay the same picture. Text
is large enough to read when GitHub scales a picture to the width of its page. Fonts differ between systems, so leave
some room at the end of a line.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

FONT = "Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif"
ROUND = 'stroke-linecap="round" stroke-linejoin="round"'

# Every accent is a pair: the strong color for lines and titles, and the soft one behind them.
THEMES = {
    "light": {"page": "#f7f9fd", "card": "#ffffff", "edge": "#cbd5e4", "text": "#1b2333", "soft": "#4a5873",
              "arrow": "#6b7a94", "blue": ("#2459c4", "#e6eeff"), "violet": ("#6a3fc8", "#f1ebff"),
              "green": ("#17703f", "#e4f5ea"), "amber": ("#8a5a00", "#fdf2da"), "red": ("#b02a39", "#fdecee")},
    "dark": {"page": "#0f1420", "card": "#171e2e", "edge": "#2f3b58", "text": "#e6ebf5", "soft": "#a9b5cd",
             "arrow": "#7f8eac", "blue": ("#8fb0ff", "#1a2745"), "violet": ("#c3a6ff", "#251d42"),
             "green": ("#6fdc9f", "#14301f"), "amber": ("#ffcf7d", "#32260e"), "red": ("#ff9aa4", "#381a20")},
}

# 24 by 24 line drawings, the same ones the pages use where they have them.
ICONS = {
    "phone": "M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A15 15 0 0 1 3 6a2 2 0 0 1 2-2z",
    "voice": "M4 10v4M8 6v12M12 3v18M16 7v10M20 10v4",
    "keypad": "M5 5h.01M12 5h.01M19 5h.01M5 12h.01M12 12h.01M19 12h.01M5 19h.01M12 19h.01M19 19h.01",
    "idea": "M12 3l1.9 5.6L19.5 10.5 13.9 12.4 12 18l-1.9-5.6L4.5 10.5 10.1 8.6zM19 16v5M16.5 18.5h5",
    "shield": "M12 3l8 3v6c0 4.6-3.4 7.7-8 9-4.6-1.3-8-4.4-8-9V6zM8.5 12l2.5 2.5 4.5-5",
    "check": "M5 12.5l4.5 4.5L19 7.5",
    "book": "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11M9 8h6",
    "person": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.6-6 8-6s8 2 8 6",
    "eye": "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
    "screen": "M3 5h18v11H3zM9 20h6M12 16v4",
    "headset": "M4 14v-2a8 8 0 0 1 16 0v2M4 13h3v6H5a1 1 0 0 1-1-1zM20 13h-3v6h2a1 1 0 0 0 1-1zM19 19c0 2-2 2-5 2",
    "relay": "M4 8h14M14 4l4 4-4 4M20 16H6M10 12l-4 4 4 4",
    "tools": "M4 6h16M4 12h16M4 18h16M9 4v4M15 10v4M7 16v4",
    "store": "M12 8c4.4 0 8-1.1 8-2.5S16.4 3 12 3 4 4.1 4 5.5 7.6 8 12 8zM4 5.5v13C4 19.9 7.6 21 12 21s8-1.1 8-2.5v-13"
             "M4 12c0 1.4 3.6 2.5 8 2.5s8-1.1 8-2.5",
    "chart": "M4 4v16h16M8 15l4-5 3 3 5-7",
    "key": "M8 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM12 12h9M18 12v4M15 12v3",
    "again": "M4 12a8 8 0 1 0 2.5-5.8M4 4v4.5h4.5",
    "missed": "M6 6l12 12M18 6L6 18",
}


class Picture:
    def __init__(self, theme: str, width: int, height: int, label: str, *, page: bool = True):
        self.theme, self.width, self.height, self.label = THEMES[theme], width, height, label
        self.parts: list[str] = []
        if page:
            self.parts.append(f'<rect width="{width}" height="{height}" rx="16" fill="{self.color("page")}"/>')

    def color(self, name: str, soft: bool = False) -> str:
        value = self.theme[name]
        return value if isinstance(value, str) else value[soft]

    def box(self, x, y, width, height, *, fill="card", edge="edge", radius=12, soft=False, thick=1.0):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" '
                          f'fill="{self.color(fill, soft)}" stroke="{self.color(edge)}" stroke-width="{thick}"/>')

    def text(self, x, y, words, size=15, color="soft", weight=400, anchor="start", spacing=0.0):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{self.color(color)}" '
                          f'text-anchor="{anchor}"' + (f' letter-spacing="{spacing}"' if spacing else "")
                          + f">{escape(words)}</text>")

    def lines(self, x, y, words, size=15, step=21, **how):
        """Several lines of text, separated by |."""
        for i, line in enumerate(words.split("|")):
            self.text(x, y + i * step, line, size, **how)

    def icon(self, name, x, y, color, size=36, *, plain=False):
        """The drawing in a small tile whose top left corner is at x, y."""
        self.box(x, y, size, size, fill="card" if plain else color, edge="edge" if plain else color, radius=9,
                 soft=not plain, thick=1 if plain else 0)
        scale = size / 36 * 0.92
        inset = (size - 24 * scale) / 2
        place = f"translate({x + inset:g} {y + inset:g}) scale({scale:g})"
        self.parts.append(f'<path d="{ICONS[name]}" transform="{place}" fill="none" stroke="{self.color(color)}" '
                          f'stroke-width="{3.4 if name == "keypad" else 1.9}" {ROUND}/>')

    def arrow(self, *points, color="arrow", dashed=False, both=False, head=True, thick=2):
        """A line through the points, with rounded corners and a head at the end."""
        path = f"M{points[0][0]} {points[0][1]}"
        for before, corner, after in zip(points, points[1:], points[2:], strict=False):
            path += f" L{_toward(corner, before)} Q{corner[0]} {corner[1]} {_toward(corner, after)}"
        path += f" L{points[-1][0]} {points[-1][1]}"
        heads = ([_head(points[-2], points[-1])] if head else []) + ([_head(points[1], points[0])] if both else [])
        stroke = f'fill="none" stroke="{self.color(color)}" stroke-width="{thick}" {ROUND}'
        self.parts.append(f'<path d="{path}" {stroke}' + (' stroke-dasharray="2 6"' if dashed else "") + "/>")
        self.parts.extend(f'<path d="{head}" {stroke}/>' for head in heads)

    def svg(self) -> str:
        return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
                          f'width="{self.width}" height="{self.height}" font-family="{FONT}" role="img" '
                          f'aria-label="{escape(self.label)}">', *self.parts, "</svg>"]) + "\n"


def _toward(corner, other, distance=10) -> str:
    x, y = corner
    dx, dy = other[0] - x, other[1] - y
    length = abs(dx) + abs(dy)
    return f"{x + dx / length * distance:g} {y + dy / length * distance:g}"


def _head(start, end, size=7) -> str:
    x, y = end
    if start[1] == y:
        back = x - size if start[0] < x else x + size
        return f"M{back} {y - size} L{x} {y} L{back} {y + size}"
    back = y - size if start[1] < y else y + size
    return f"M{x - size} {back} L{x} {y} L{x + size} {back}"


HERO = [
    ("Caller asks", "phone", "amber", "Browser or|phone", "Just talks. Can|interrupt, or type|in the browser."),
    ("Agent proposes", "voice", "violet", "Foundry|voice agent",
     "Looks up records|and policy, then|suggests a change."),
    ("API enforces", "shield", "blue", "Policy in code,|over MCP",
     "Identity, rules and|limits. The model|can't skip them."),
    ("Caller agrees", "check", "green", "Read-back,|then a yes",
     "Nothing changes|before a clear yes|to the exact words."),
    ("People step in", "headset", "amber", "Associate|desk",
     "When policy or the|caller asks. They|see the whole case."),
]
HERO_FACTS = ["Every change is audited", "Offline and live evals", "Deploy with Bicep or Terraform"]


def hero(theme: str) -> str:
    """The five steps for the README."""
    width, gap = 196, 46
    picture = Picture(theme, 1200, 420, "How a call works in five steps", page=False)
    for i, (title, icon, color, service, about) in enumerate(HERO):
        x = 20 + i * (width + gap)
        core = title in ("Agent proposes", "API enforces")
        picture.box(x, 20, width, 300, fill=color if core else "card", soft=True, edge=color, radius=14, thick=2)
        picture.icon(icon, x + 18, 40, color, 44, plain=core)
        picture.text(x + width - 18, 68, str(i + 1), 22, color, 700, "end")
        picture.text(x + 18, 122, title, 21, "text", 700)
        picture.lines(x + 18, 154, service, 19, 24, color=color, weight=600)
        picture.parts.append(f'<path d="M{x + 18} 200H{x + width - 18}" stroke="{picture.color("edge")}"/>')
        picture.lines(x + 18, 232, about, 18, 25)
        if i:
            last = i == len(HERO) - 1
            picture.arrow((x - gap + 8, 170), (x - 8, 170), thick=3, dashed=last)
    picture.box(20, 344, 1160, 56)
    for i, fact in enumerate(HERO_FACTS):
        third = 1160 / 3
        picture.text(20 + third * (i + 0.5), 379, fact, 19, "text", 600, "middle")
        if i:
            picture.parts.append(f'<path d="M{20 + third * i:g} 358v28" stroke="{picture.color("edge")}"/>')
    return picture.svg()


STEPS = [
    ("Call", "phone", "amber", "From a browser, or by|phone through Twilio|or Teams Phone."),
    ("Talk", "voice", "violet", "The voice agent listens,|speaks, and stops when|it's interrupted."),
    ("Verify", "keypad", "blue", "The code goes from the|keypad to the API. The|model never gets it."),
    ("Propose", "idea", "violet", "The agent reads records|and policy with its tools,|then proposes a change."),
    ("Check", "shield", "blue",
     "The API checks identity, rules and|limits. It also words the sentence|that is read back to the caller."),
    ("Agree", "check", "green",
     "The caller has to say yes to that|sentence. Then the API makes the|change, exactly once."),
    ("Record", "book", "blue",
     "The audit trail names who agreed,|and to what. Azure Monitor gets|timings, tokens and failures."),
]
SIDES = [
    ("08 / ASSOCIATE DESK", "Take over, or call back", "headset", "amber",
     "An associate sees who is calling, why, and what|is prepared. Then a person decides."),
    ("09 / SUPERVISOR", "Watch, limit, stop", "eye", "green",
     "A supervisor reads along, sets the limits, and|can switch the assistant off."),
]
FAILURES = [
    ("The assistant is lost", "again", "The call stays open and|waits for an associate."),
    ("Nobody is free", "person", "The request becomes a callback,|if there's a number to call."),
    ("The caller hangs up", "missed", "Without a yes, nothing changed.|An open request gets a callback."),
]


def call(theme: str) -> str:
    """One call from hello to audit, for the catalog and the walkthrough."""
    picture = Picture(theme, 1040, 800, "From a spoken request to an audited change")
    picture.text(28, 46, "From a spoken request to an audited change", 28, "text", 700)
    picture.text(28, 74, "The voice agent talks. The API decides, and keeps a record of who agreed to what.", 16)
    picture.box(24, 98, 992, 368, fill="violet", soft=True, radius=16)
    picture.text(44, 128, "THE CALL", 14, "violet", 700, spacing=1.2)

    places = [(44 + i * 244, 144, 220) for i in range(4)] + [(44 + i * 324, 314, 304) for i in range(3)]
    for number, ((title, icon, color, about), (x, y, width)) in enumerate(zip(STEPS, places, strict=True), 1):
        picture.box(x, y, width, 130)
        picture.icon(icon, x + 14, y + 12, color, 34)
        picture.text(x + 58, y + 35, title, 18, "text", 700)
        tint = picture.color(color, soft=True)
        picture.parts.append(f'<circle cx="{x + width - 24}" cy="{y + 29}" r="12" fill="{tint}"/>')
        picture.text(x + width - 24, y + 34, str(number), 13, color, 700, "middle")
        picture.lines(x + 14, y + 72, about)
        if number not in (4, 7):
            picture.arrow((x + width + 3, y + 65), (places[number][0] - 4, y + 65))
    picture.arrow((886, 277), (886, 294), (196, 294), (196, 310))

    for (label, title, icon, color, about), x in zip(SIDES, (24, 528), strict=True):
        picture.box(x, 496, 488, 132, fill=color, soft=True, radius=16)
        picture.icon(icon, x + 18, 514, color, 38, plain=True)
        picture.text(x + 72, 526, label, 14, color, 700, spacing=1.2)
        picture.text(x + 72, 552, title, 18, "text", 700)
        picture.lines(x + 72, 582, about)
    picture.arrow((268, 447), (268, 492), color="amber", dashed=True)
    picture.arrow((772, 447), (772, 492), color="green", dashed=True)

    picture.box(24, 644, 992, 132, fill="red", soft=True, radius=16)
    picture.text(44, 672, "10 / WHEN SOMETHING GOES WRONG", 14, "red", 700, spacing=1.2)
    for (title, icon, about), x in zip(FAILURES, (44, 368, 692), strict=True):
        picture.icon(icon, x, 690, "red", 34, plain=True)
        picture.text(x + 48, 702, title, 17, "text", 700)
        picture.lines(x + 48, 726, about)
    return picture.svg()


def architecture(theme: str) -> str:
    """What runs where, and which identity each connection uses."""
    picture = Picture(theme, 1200, 800, "What runs where, and which identity each connection uses")

    def card(x, y, width, height, title, icon, color, about, *, strong=False):
        fill, edge, thick = (color, color, 2) if strong else ("card", "edge", 1)
        picture.box(x, y, width, height, fill=fill, soft=True, edge=edge, thick=thick)
        picture.icon(icon, x + 12, y + 12, color, 32, plain=strong)
        picture.text(x + 54, y + 34, title, 17, "text", 700)
        picture.lines(x + 14, y + 68, about, 15, 20)

    def area(x, y, width, height, title, color):
        picture.box(x, y, width, height, fill=color, soft=True, radius=16)
        picture.text(x + 18, y + 28, title, 14, color, 700, spacing=1.2)

    area(24, 24, 210, 560, "PEOPLE", "amber")
    area(334, 24, 540, 560, "AZURE CONTAINER APPS: THE API", "blue")
    area(974, 24, 202, 560, "FOUNDRY PROJECT", "violet")

    card(38, 66, 182, 150, "Caller", "screen", "amber",
         "In a browser or by|phone. The code goes|over the keypad.")
    card(38, 300, 182, 112, "Associate", "headset", "amber", "Takes the calls that|need a person.")
    card(38, 428, 182, 132, "Supervisor", "eye", "amber", "Reads along, sets|limits, can stop the|assistant.")

    card(350, 66, 508, 150, "Call relay", "relay", "blue",
         "Carries the sound both ways and lets a person join the call.|"
         "It hears what was read back and what the caller answered,|"
         "and passes the code on without showing it to the model.")
    card(350, 300, 150, 260, "Desk", "screen", "blue",
         "The queue, the|caller's records|and the change|that is waiting.||The supervisor's|page.")
    card(526, 300, 156, 260, "Engine", "shield", "blue",
         "Decides every|change: identity,|rules, limits and|consent.||Writes the audit|trail.", strong=True)
    card(708, 300, 150, 260, "MCP tools", "tools", "blue",
         "The only way in|for the agent.||Nine tools,|none of which|can skip a rule.")

    card(988, 66, 174, 494, "Voice agent", "voice", "violet",
         "Speech in and out,|with interruptions.||A realtime model|that Foundry runs.||"
         "Instructions and|greeting from the|scenario pack.||It can ask for a|change. It can't|make one.||"
         "Where it answers the|phone itself, it can|transfer the call.", strong=True)

    card(38, 664, 182, 112, "Entra ID", "key", "green", "Signs people in and|says who may do what.")
    card(350, 664, 290, 112, "Table Storage", "store", "green",
         "Records, calls, tickets, settings|and the audit trail.")
    card(664, 664, 194, 112, "Azure Monitor", "chart", "green", "Metrics, traces, a|workbook, six alerts.")
    card(974, 664, 202, 112, "Phone line", "phone", "amber", "Teams Phone, or Twilio|without the API.")

    def edge(*points, words="", at=None, anchor="middle", **how):
        picture.arrow(*points, **how)
        if words:
            picture.lines(*at, words, 14, 18, color="text", anchor=anchor)

    edge((224, 150), (346, 150), both=True, words="WebSocket,|also for phone|calls (Twilio)", at=(284, 100))
    edge((862, 150), (984, 150), both=True, words="WebSocket,|API's identity", at=(924, 118))
    edge((984, 430), (862, 430), words="Tool calls,|project's|identity", at=(924, 380))
    edge((224, 430), (346, 430), words="HTTPS,|app roles", at=(284, 400))
    edge((604, 220), (604, 296))
    picture.lines(616, 250, "What was said,|and the code", 14, 18, color="text")
    edge((504, 430), (522, 430))
    edge((704, 430), (686, 430))
    edge((604, 564), (604, 660), words="API's identity", at=(594, 630), anchor="end")
    edge((783, 588), (783, 660), dashed=True)
    edge((1075, 588), (1075, 624), (783, 624), dashed=True, head=False)
    edge((129, 588), (129, 660), both=True, words="Sign-in", at=(140, 630), anchor="start")
    edge((1130, 660), (1130, 564))
    return picture.svg()


PICTURES = {"hero": hero, "call": call, "architecture": architecture}


def main() -> None:
    folder = Path(__file__).parent
    for name, draw in PICTURES.items():
        for theme in THEMES:
            (folder / f"{name}-{theme}.svg").write_text(draw(theme), encoding="utf-8")


if __name__ == "__main__":
    main()
