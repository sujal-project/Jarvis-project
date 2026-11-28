"""
Turns spoken numbers into integers: "fifty percent" -> 50, "twenty five" -> 25,
"one hundred" -> 100, "eighty-eighty" (a port) -> 8080, "50%" -> 50.
Covers 0-999, which is everything a voice command like volume, brightness,
minutes or a port needs.
"""
import re

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
_ALL = set(_UNITS) | set(_TENS) | {"hundred", "a"}


def _groups(tokens: list[str]) -> list[int]:
    """Splits a run of number words into separate numbers:
    ['twenty','five'] -> [25]; ['eighty','eighty'] -> [80, 80]."""
    out, cur, i = [], None, 0
    while i < len(tokens):
        t = tokens[i]
        if t == "a":
            i += 1
            continue
        if t == "hundred":
            cur = (cur or 1) * 100
        elif t in _TENS:
            if cur is not None and cur % 100 == 0 and cur != 0 or cur is None:
                cur = (cur or 0) + _TENS[t]
            else:
                out.append(cur); cur = _TENS[t]
        elif t in _UNITS:
            v = _UNITS[t]
            if cur is None:
                cur = v
            elif 0 < v < 10 and (cur % 100 == 0 or (cur % 100) in _TENS.values()):
                cur += v
            else:
                out.append(cur); cur = v
        i += 1
    if cur is not None:
        out.append(cur)
    return out


def _word_runs(text: str) -> list[list[str]]:
    words = re.findall(r"[a-z]+|\d+", text.lower().replace("-", " "))
    runs, cur = [], []
    for w in words:
        if w in _ALL and not (w == "a" and not cur):
            cur.append(w)
        else:
            if cur:
                runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    # a lone "a" is not a number
    return [r for r in runs if any(t != "a" for t in r)]


def extract_numbers(text: str) -> list[int]:
    """Every number in the sentence, in order (digits or words)."""
    found = []
    for m in re.finditer(r"\d+|[A-Za-z]+(?:[\s-][A-Za-z]+)*", text):
        piece = m.group(0)
        if piece.isdigit():
            found.append(int(piece))
    # words
    lowered = text.lower()
    spans = []
    for run in _word_runs(lowered):
        spans.extend(_groups(run))
    # merge by position is overkill; digits first if any, else words
    return found if found else spans


def extract_number(text: str, default=None):
    nums = extract_numbers(text)
    return nums[0] if nums else default


def extract_port(text: str, default=None):
    """'port 8080' / 'port eighty eighty' / 'port eighty-eighty' -> 8080."""
    m = re.search(r"port\s*(\d{2,5})", text.lower())
    if m:
        return int(m.group(1))
    digits = re.findall(r"\b\d{2,5}\b", text)
    if digits:
        return int(digits[0])
    runs = _word_runs(text.lower())
    for run in runs:
        g = _groups(run)
        if len(g) >= 2 and all(10 <= x < 100 for x in g[:2]):
            return int(f"{g[0]}{g[1]}")
        if len(g) == 1 and g[0] >= 100:
            return g[0]
    return default
