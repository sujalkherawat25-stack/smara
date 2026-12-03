"""The words of a reminder, as the person it is for should read them.

A scheduled task's note is written by the model, which knows the person as 'the owner', and came out as 'Remind the owner to
call mom'. That wording is ours, not theirs: they should read 'call mom'. The lead is removed when a task is saved and
again wherever a saved one is shown or run, so reminders saved earlier read right too. Only a lead (or the Hindi closing
'... ki yaad dilana') addressed to the owner is removed; the rest of the note is left exactly as written, and a reminder
about somebody else ('remind the shop owner', 'Ravi ko yaad dilana') is not touched."""
import re

_END = r"(?![\wऀ-ॿ])"                     # \b does not work after a Devanagari vowel sign
_EN_WHO = r"(?:the\s+)?(?:owner|user)"
_HI_WHO = r"(?:owner|user|ma+lik)"
_DEV_WHO = r"(?:ओनर|मालिक|यूज़र|यूजर|उपयोगकर्ता)"
_HI_TELL = r"(?:yaa?d\s+(?:dil|kara)[a-z]*|remind\s+kar[a-z]*)(?:\s+(?:do|de|dein|den|hai|hain))?"
_DEV_TELL = r"(?:याद\s+(?:दिला|करा)[ऀ-ॿ]*|रिमाइंड\s+कर[ऀ-ॿ]*)(?:\s+(?:दें|दो|दे|है|हैं))?"
_SEP = r"\s*[:,\-–—]\s*"

_LEADS = [re.compile(p, re.I) for p in (
    # Remind the owner to ... / about ... / that ... / : ...
    rf"(?:please\s+)?(?:remind|nudge|ping)\s+{_EN_WHO}(?:\s+(?:to|about|that){_END}\s*|{_SEP}|\s+(?=it'?s\s))",
    rf"(?:please\s+)?(?:send|give)\s+{_EN_WHO}\s+a\s+reminder(?:\s+(?:to|about|that){_END}\s*|{_SEP})",
    rf"(?:a\s+)?reminder\s+(?:for|to)\s+{_EN_WHO}(?:\s+(?:to|about|that){_END}\s*|{_SEP})",
    # Owner ko yaad dilana ki ... / Yaad dilao owner ko ki ...
    rf"{_HI_WHO}\s+ko\s+{_HI_TELL}(?:\s+ki{_END}\s*|{_SEP})",
    rf"{_HI_TELL}\s+{_HI_WHO}\s+ko(?:\s+ki{_END}\s*|{_SEP})",
    rf"{_DEV_WHO}\s+को\s+{_DEV_TELL}(?:\s+कि{_END}\s*|{_SEP})",
    rf"{_DEV_TELL}\s+{_DEV_WHO}\s+को(?:\s+कि{_END}\s*|{_SEP})",
)]

# Owner ko <what> ki yaad dilana
_AROUND = [re.compile(p, re.I | re.S) for p in (
    rf"{_HI_WHO}\s+ko\s+(?P<what>.+?)\s+(?:(?:ki|ke\s+liye|ke\s+baa?re\s+m(?:e|ein|ain))\s+){_HI_TELL}\s*[.!।]*",
    rf"{_DEV_WHO}\s+को\s+(?P<what>.+?)\s+(?:(?:की|के\s+लिए|के\s+बारे\s+में)\s+){_DEV_TELL}\s*[.!।]*",
)]


def _plain_verb(what: str) -> str:
    """'mummy ko call karne' (as it stood before 'ki yaad dilana') reads on its own as 'mummy ko call karna'."""
    what = re.sub(r"\b(kar|de|le|bhar|bhej|ja|kha|pee|mil)ne$", r"\1na", what, flags=re.I)
    return re.sub(r"(कर|दे|ले|भर|भेज|जा|खा|पी|मिल)ने$", r"\1ना", what)


def for_reader(text: str) -> str:
    """`text` without the internal 'remind the owner to' wording; unchanged when it has none."""
    text = str(text or "").strip()
    for p in _AROUND:
        if m := p.fullmatch(text):
            return _plain_verb(m.group("what").strip()) or text
    for p in _LEADS:
        if m := p.match(text):
            return text[m.end():].strip() or text
    return text


def clean_payload(payload: dict) -> dict:
    """A task's payload with its note as it should read."""
    if not (payload or {}).get("instruction"):
        return payload
    return {**payload, "instruction": for_reader(payload["instruction"])}
