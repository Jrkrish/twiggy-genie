"""Two things about a message that code decides, because an AI does not reliably get them right:
did the user clearly say yes, and did they say anything at all about the food they want?

Both work the same way: every word is compared with a short list, and one unexpected word changes the answer.
"""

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


def _words(message: str) -> list[str]:
    return re.findall(r"[\u0900-\u097f]+|[^\W_]+", message.lower())  # Hindi script, or letters and digits


def is_clear_yes(message: str) -> bool:
    """True only if every word is a yes or harmless. "Yes but add a coke" and "yes?" are not a yes."""
    if "?" in message:
        return False
    words = _words(message)
    if not words or any(w not in _YES and w not in _HARMLESS for w in words):
        return False
    return any(w in _YES for w in words) or any(phrase in " ".join(words) for phrase in _YES_PHRASES)


# Words that say someone wants food, but not what food. In English and Hinglish.
_SAYS_NOTHING = set(
    """
    i im am m ve d s t me my we us you your genie hi hello hey there please can could would will should do does dont don not
    want need get give bring show find order have eat eating food something anything whatever everything some any thing things
    nice good great tasty yummy delicious a an the to for of is are it what now today tonight just really very so too
    feel like feeling hungry starving feed suggest recommend surprise pick choose decide know sure idea mood in on and or else up
    bhook bhukh lagi laga hai hain yaar bhai mujhe hume kuch khana khane khila khilao khaun khau do de dedo chahiye accha acha
    achha badhiya batao bata bolo main mein ko hoon hu ho raha rahi aaj abhi karo kar mangwa mangao ji kya bhi
    """.split()
)


def says_nothing_about_food(message: str) -> bool:
    """True for "I'm hungry" or "suggest something nice". Any other word, even an unknown one like "sushi", is worth a search."""
    return all(word in _SAYS_NOTHING for word in _words(message))
