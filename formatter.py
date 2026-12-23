"""Turn the service's JSON into WhatsApp messages."""

LIMIT = 1500     # Twilio rejects a WhatsApp body over 1600 characters
MAX_PARTS = 8    # avoid flooding the chat on a very empty train


def _coach_block(coach):
    by_type = {}
    for berth in coach["berths"]:
        name = berth.get("type_name") or berth.get("type") or "Berth"
        by_type.setdefault(name, []).append(str(berth["number"]))
    lines = [f"*{coach['coach']}* ({coach['class']}): {coach['vacant']} vacant"]
    lines += [f"{name}: {', '.join(numbers)}" for name, numbers in by_type.items()]
    return "\n".join(lines)


def _notes(data):
    notes = []
    berths = [b for coach in data["coaches"] for b in coach["berths"]]
    if "approximate" in data.get("source", ""):
        notes.append("⚠️ This is an *approximate* chart, not the final one.")
        if berths and all(b.get("type") == "R" for b in berths):
            notes.append("⚠️ Only side lower berths show as vacant. These are often "
                         "held for RAC passengers, so they may not be free.")
    if not data.get("verified", False):
        notes.append("⚠️ Some counts did not match. The list may be incomplete.")
    notes.append("Please confirm with the TTE.")
    return "\n".join(notes)


def format_vacancy(data):
    """Return a list of messages, each within WhatsApp's size limit."""
    route = data["from_station"]
    if data.get("to_station"):
        route += f" → {data['to_station']}"
    total = data.get("total_vacant")
    header = (f"🚆 *Train {data['train_number']}* | {route}\n"
              f"Date: {data['journey_date']} | Class: {data['berth_class']}\n"
              f"Vacant berths: *{'unknown' if total is None else total}*")

    blocks = [_coach_block(coach) for coach in data["coaches"]]
    if not blocks:
        blocks = ["No vacant berths are listed for this search."]

    parts = [header]
    for block in blocks + [_notes(data)]:
        if len(parts[-1]) + len(block) + 2 <= LIMIT:
            parts[-1] += "\n\n" + block
        else:
            parts.append(block)

    if len(parts) > MAX_PARTS:
        parts = parts[:MAX_PARTS - 1] + [
            "The list is too long to show in full. Search again with one class.\n\n" + _notes(data)
        ]
    return parts
