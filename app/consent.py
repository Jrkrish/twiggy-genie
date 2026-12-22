"""Did the user clearly say yes? Decided by code, so the AI cannot talk itself into an order."""

import re

_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "proceed",
    "haan", "haa", "han", "bilkul", "हाँ", "हां",
}
_YES_PHRASES = ("go ahead", "place it", "place the order", "place order", "order it", "do it", "kar do")
# Words that may come along with a yes without changing what was agreed.
_HARMLESS = {
    "please", "place", "the", "my", "this", "it", "order", "now", "go", "ahead", "do", "that", "is", "s", "looks", "look",
    "good", "great", "perfect", "fine", "correct", "right", "thanks", "thank", "you", "genie", "i", "to", "all", "am",
    "kar", "karo", "ji", "hai", "theek", "thik", "bhai", "de", "still", "want",
}


def is_clear_yes(message: str) -> bool:
    """True only if every word is a yes or harmless. "Yes but add a coke" and "yes?" are not a yes."""
    if "?" in message:
        return False
    words = re.findall(r"[\u0900-\u097f]+|[^\W_]+", message.lower())  # Hindi script, or letters and digits
    if not words or any(w not in _YES and w not in _HARMLESS for w in words):
        return False
    return any(w in _YES for w in words) or any(phrase in " ".join(words) for phrase in _YES_PHRASES)
