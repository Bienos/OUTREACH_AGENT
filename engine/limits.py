"""How much the tool does at once or in a day. Pat chose on 31 December 2026 that nothing is limited, so the settings hold null. A number there puts a limit back, without a change in the code."""
NONE = 10 ** 9


def most(setting) -> int | float:
    """null in config/ is no limit."""
    return NONE if setting is None else setting


def said(text: str | None, without: int = 0) -> int:
    """A limit from the server's settings: a number, 0 is off, 'all' is no limit. Anything else counts as not said."""
    text = (text or "").strip().lower()
    return NONE if text == "all" else int(text) if text.isdecimal() else without
