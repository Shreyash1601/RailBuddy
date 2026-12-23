"""
Read journey details from a picture of a train ticket (IRCTC e-ticket, app screenshot or counter ticket).

    python ticket_reader.py ticket.jpg

OCR: pip install rapidocr onnxruntime
"""
import json
import re
import sys
from datetime import date

MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
DATE = (r"(?<!\d)(\d{1,2})\s*[-/. ]?\s*(" + "|".join(MONTHS) + r")[A-Z]*\.?\s*[-/., ]?\s*(\d{4}|\d{2}(?!\d|:))"
        r"|(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2}(?!\d|:))")
TIME = r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?![\d./-])"
STATION = r"([A-Z][A-Z .&'-]{1,40}?)\s*[\(\[]\s*([A-Z]{2,5})\s*[\)\]]"
NOT_A_STATION = re.compile(r"CLASS|SLEEPER|TIER|CHAIR|QUOTA|GENERAL|TATKAL|\bAC\b|FIRST|SECOND|THIRD|LADIES")
# Words that start another field, so a value never runs into its neighbour
LABELS = re.compile(r"BOOKED\s*FROM|BOARDING|(?<![A-Z])TO(?![A-Z])|DEPARTURE|ARRIVAL|START\s*DATE|"
                    r"DATE\s*OF|PNR|TRAIN|CLASS|QUOTA|DISTANCE|BOOKING")

_engine = None


def read_image(path):
    """Return the text boxes in the image as (text, left, top, right, bottom)."""
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR  # loaded on first use; models may download then
        _engine = RapidOCR()
    result = _engine(str(path))
    if result.boxes is None:
        return []
    return [(text, min(p[0] for p in box), min(p[1] for p in box),
             max(p[0] for p in box), max(p[1] for p in box))
            for box, text in zip(result.boxes, result.txts)]


def _rows(boxes):
    """Group boxes into printed lines, top to bottom and left to right."""
    rows = []
    for box in sorted(boxes, key=lambda b: (b[2] + b[4]) / 2):
        middle = (box[2] + box[4]) / 2
        if rows and middle - rows[-1][0] <= 0.6 * (box[4] - box[2]):
            rows[-1][1].append(box)
        else:
            rows.append((middle, [box]))
    return [sorted(items, key=lambda b: b[1]) for _, items in rows]


def _near(rows, label):
    """
    For every place the label appears, yield the text that could be its value:
    first what follows on the same line, then what is printed underneath.
    """
    for number, row in enumerate(rows):
        for position, box in enumerate(row):
            found = re.search(label, box[0])
            if not found:
                continue
            after = " ".join([box[0][found.end():]] + [b[0] for b in row[position + 1:]])
            stop = LABELS.search(after)
            yield after[:stop.start()] if stop else after

            # Column below: boxes overlapping the label sideways, up to the next two lines.
            height = box[4] - box[2]
            left, right = box[1] - height, box[3] + height
            below = []
            for lower in rows[number + 1:number + 3]:
                below += [b[0] for b in lower
                          if b[1] < right and b[3] > left and left - 3 * height <= b[1]
                          and b[2] - box[4] < 4 * height]
            yield " ".join(below)


def _first(rows, label, pattern):
    for text in _near(rows, label):
        found = re.search(pattern, text)
        if found:
            return found
    return None


def _date(match):
    if not match:
        return None
    day, month, year, day2, month2, year2 = match.groups()
    if day:
        month = MONTHS.index(month) + 1
    else:
        day, month, year = day2, month2, year2
    year = int(year)
    try:
        return date(year + 2000 if year < 100 else year, int(month), int(day)).isoformat()
    except ValueError:
        return None


def _time(rows, label):
    """(time, date) printed for Departure or Arrival; either may be None."""
    for text in _near(rows, label):
        when = re.search(TIME, text)
        if when:
            day = re.search(DATE, text[when.end():]) or re.search(DATE, text)
            return f"{int(when[1]):02d}:{when[2]}", _date(day)
    return None, None


def _station_in(text):
    for found in re.finditer(STATION, text):
        name = found[1].strip(" .-")
        if not NOT_A_STATION.search(name):
            return {"name": name, "code": found[2]}
    return None


def _station(rows, label):
    for text in _near(rows, label):
        station = _station_in(text)
        if station:
            return station
    return None


# Passenger status as printed, e.g. CNF/B2/35/LOWER, RAC/S1/7 or WL/12
ALLOTTED = r"\b(CNF|RAC)\s*/\s*([A-Z]{1,2}\d{1,2})\s*/\s*(\d{1,3})(?!\d)"
WAITING = r"\b((?:GN|RL|PQ|TQ|RS)?WL)\s*/?\s*(\d{1,3})(?!\d)"


def _seats(rows):
    """One entry per passenger: status, with coach and seat only if confirmed."""
    passengers = []
    for row in rows:
        line = " ".join(b[0] for b in row)
        # A line shows booking status then current status, so the last one counts.
        found = sorted([*re.finditer(ALLOTTED, line), *re.finditer(WAITING, line)], key=lambda m: m.start())
        if not found:
            continue
        latest = found[-1]
        if latest.re.pattern == ALLOTTED and latest[1] == "CNF":
            passengers.append({"status": latest[1], "coach": latest[2], "seat": int(latest[3])})
        else:
            status = "RAC" if latest[1] == "RAC" else f"{latest[1]} {int(latest[2])}"
            passengers.append({"status": status, "coach": None, "seat": None})
    if passengers:
        return passengers

    # Counter tickets label the coach and seat separately. RAC is not confirmed.
    if any(re.search(r"\bRAC\b", box[0]) for row in rows for box in row):
        return [{"status": "RAC", "coach": None, "seat": None}]
    coach = _first(rows, r"\bCOACH(\s*(NO|NUMBER)\b)?\.?", r"\b([A-Z]{1,2}\d{1,2})\b")
    seat = _first(rows, r"\b(SEAT|BERTH)(\s*/\s*(SEAT|BERTH))?(\s*(NO|NUMBER)\b)?\.?", r"(?<![A-Z\d])(\d{1,3})(?!\d)")
    if coach or seat:
        return [{"status": "CNF", "coach": coach[1] if coach else None, "seat": int(seat[1]) if seat else None}]
    return []


def extract(boxes):
    """
    Turn OCR text boxes into ticket details. Anything not found is None,
    except arrival_time and arrival_date, which are left out.
    """
    boxes = [(text.upper(), *rest) for text, *rest in boxes]
    rows = _rows(boxes)
    text = "\n".join(" ".join(b[0] for b in row) for row in rows)

    # PNR is 10 digits; counter tickets print it as 123-4567890. A phone number is also
    # 10 digits, so it must sit next to the PNR label.
    found = _first(rows, r"PNR(\s*(NO|NUMBER)\b)?\.?", r"(?<!\d)(\d{3})\s*-?\s*(\d{7})(?!\d)")
    pnr = found[1] + found[2] if found else None

    found = (re.search(r"(?<!\d)(\d{5})\s*/", text)
             or _first(rows, r"TRAIN(\s*(NO|NUMBER)\b)?\.?(\s*/\s*NAME)?", r"(?<!\d)(\d{5})(?!\d)"))
    train = found[1] if found else None

    every = [s for s in (_station_in(m[0]) for m in re.finditer(STATION, text)) if s]
    origin = _station(rows, r"BOOKED\s*FROM|\bFROM\b")
    boarding = _station(rows, r"BOARDING(\s*(AT|STATION|POINT))?")
    destination = _station(rows, r"(?<![A-Z])(TO|RESERVATION\s*UP\s*TO)(?![A-Z])")
    boarding = boarding or origin or (every[0] if every else None)
    destination = destination or (every[-1] if len(every) > 1 else None)

    departs, departure_date = _time(rows, r"DEPARTURE|\bDEP\b")
    arrives, arrival_date = _time(rows, r"ARRIVAL|\bARR\b")
    start_date = _date(_first(rows, r"START\s*DATE", DATE))
    boarding_date = _date(_first(rows, r"DATE\s*OF\s*(BOARDING|JOURNEY)|JOURNEY\s*DATE|\bDOJ\b", DATE))

    details = {
        "pnr": pnr,
        "train_number": train,
        "boarding_station": boarding,
        "departure_time": departs,
        "destination": destination,
        "arrival_time": arrives,
        "arrival_date": arrival_date,
        "journey_date": boarding_date or departure_date or start_date,
        "train_start_date": start_date,
        "passengers": _seats(rows),
    }
    for key in ("arrival_time", "arrival_date"):  # many tickets don't print these
        if details[key] is None:
            del details[key]
    return details


ESSENTIAL = ("pnr", "train_number", "boarding_station", "destination", "journey_date")


def read_ticket(path):
    """OCR a ticket image and return its details."""
    return extract(read_image(path))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python ticket_reader.py <ticket image>")
    print(json.dumps(read_ticket(sys.argv[1]), indent=2))
