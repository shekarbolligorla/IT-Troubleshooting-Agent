"""Rule-based extractor: turns one user message into Facts with no model.

This is the default reader. It is deterministic, so the same message always
gives the same facts, which keeps the tests and the saved transcripts stable.
Its limits are listed in the README (it only knows the phrases below).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from core.types import CaseFile, Category, FixOutcome, Intent
from extract.schemas import Facts
from tools import fix_catalog

# --- device and operating system -------------------------------------------

# "DEV-1001", "dev_1001", "dev1001" or "dev 1001". With only a space in
# between, at least three digits are needed, so "dev 2 days old" is not an ID.
DEVICE_RE = re.compile(r"\bdev(?:\s*[\-_#:]\s*(\d{1,16})|\s*(\d{3,16}))\b", re.IGNORECASE)

OS_PATTERNS = [
    ("Windows 11", r"\bwin(dows)?\s*11\b"),
    ("Windows 10", r"\bwin(dows)?\s*10\b"),
    ("Windows", r"\bwindows\b"),
    ("macOS", r"\bmac\s?os\b|\bmacbook\b|\bmac\b"),
    ("Ubuntu", r"\bubuntu\b"),
    ("Linux", r"\blinux\b"),
]


def find_device_id(text: str) -> Optional[str]:
    """Return a device token in normal form (DEV-<digits>), valid or not.

    The tool gateway decides whether the ID is well formed and known. A
    malformed ID such as DEV-12 or DEV-123456789 is kept, so the agent can
    explain what a valid ID looks like.
    """
    match = DEVICE_RE.search(text)
    if match is None:
        return None
    return f"DEV-{match.group(1) or match.group(2)}"


def find_os(text: str) -> Optional[str]:
    for name, pattern in OS_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return name
    return None


# --- problem category ------------------------------------------------------

CATEGORY_PATTERNS: Dict[Category, List[str]] = {
    Category.PRINTING: [r"\bprint\w*", r"\bspooler\b", r"\btoner\b", r"\bpaper jam\w*"],
    Category.NETWORK: [
        r"\bwi-?fi\b", r"\binternet\b", r"\bnetwork\w*", r"\b(dis)?connect\w*", r"\bvpn\b", r"\bdns\b",
        r"\bethernet\b", r"\brouter\b", r"\boffline\b", r"\bonline\b", r"\bsignal\b",
        r"\bweb ?(site|page)s?\b", r"\bbrows(e|ing)\b",
    ],
    Category.PERFORMANCE: [
        r"\bslow\w*", r"\bsluggish\b", r"\blag\w*", r"\bfreez\w*", r"\bfrozen\b", r"\bhang(s|ing)?\b",
        r"\bunresponsive\b", r"\btakes forever\b", r"\bperformance\b", r"\bcpu\b", r"\bmemory\b", r"\bram\b",
        r"\bdisk\b", r"\bstorage\b", r"\boverheat\w*", r"\bfan\b", r"\bboot\w*", r"\bstart(s|ing)? up\b",
        r"\bstartup\b",
    ],
    Category.SOFTWARE: [
        r"\bapp(s|lication|lications)?\b", r"\bprogram(s|me|mes)?\b", r"\bsoftware\b", r"\binstall\w*",
        r"\bupdat\w*", r"\bcrash\w*", r"\berror (message|code)\b", r"\bwon'?t (open|start|launch|load)\b",
        r"\blicen[cs]e\w*", r"\bexcel\b", r"\boutlook\b", r"\bteams\b", r"\bbrowser\b",
    ],
}

# On a tie the more specific category wins, e.g. "can't connect to the printer" is printing.
CATEGORY_PRIORITY = [Category.PRINTING, Category.NETWORK, Category.PERFORMANCE, Category.SOFTWARE]


def category_hits(text: str) -> Dict[Category, int]:
    hits: Dict[Category, int] = {}
    for category, patterns in CATEGORY_PATTERNS.items():
        count = sum(len(re.findall(pattern, text, re.IGNORECASE)) for pattern in patterns)
        if count:
            hits[category] = count
    return hits


def classify(text: str) -> Optional[Category]:
    hits = category_hits(text)
    if not hits:
        return None
    best = max(hits.values())
    for category in CATEGORY_PRIORITY:
        if hits.get(category) == best:
            return category
    return None


# --- intent ----------------------------------------------------------------

SUMMARY_PATTERNS = [
    r"\bwhat (have|did) (we|you|i) (tried|try|done|do)\b",
    r"\bwhat('s| is| has| was) been (tried|done)\b",
    r"\bsummar(y|ise|ize)\b",
    r"\brecap\b",
    r"\bwhich fix(es)? (have|did)\b",
    r"\bwhat do you (know|have) (so far|about)\b",
    r"\bshow (me )?(the|my) case\b",
]

OUT_OF_SCOPE_PATTERNS = [
    r"\bweather\b", r"\bpoem\b", r"\bjoke\b", r"\bessay\b", r"\bhomework\b", r"\brecipe\b",
    r"\bstock (price|market)\b", r"\bbitcoin\b", r"\bcapital of\b", r"\btranslate\b", r"\bwho won\b",
    r"\bhack\w*", r"\bcrack\w*", r"\bbypass\w*",
    r"\bsomeone else'?s (password|account|email|files|laptop)\b",
    r"\b(boss|manager|colleague|coworker|co-worker)'?s (password|account|email|files|laptop)\b",
    r"\bwrite (me )?(a|an|my)\b.*\b(story|letter|speech|song)\b",
]


def _matches_any(patterns: List[str], text: str) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)


# --- did the suggested fix work? -------------------------------------------
#
# A message is read one sentence at a time, in this order:
#   1. a question, "also ...", or "not tried yet"    -> no outcome
#   2. it did not help, or the problem came back     -> failed
#   3. "not sure", "maybe"                           -> no outcome
#   4. a clear statement of success                  -> worked (unless hedged)
#   5. a short "yes" or "no" answer                  -> worked / failed
# Negation only counts as failure when it applies to the fix or to the thing
# working ("didn't help"). "It doesn't drop anymore" is success, and
# "the VPN doesn't connect" is a new symptom, not a verdict on the fix.

_NEG = r"(?:\bnot\b|n't\b|\bnever\b)"
_IN_CLAUSE = r"[^,.;!?]"  # stay inside one clause
_BAD = (
    r"(?:drop\w*|crash\w*|freez\w*|frozen|hang\w*|disconnect\w*|lag\w*|slow\w*|fail\w*|error\w*|stuck|"
    r"happen\w*|problem\w*|issue\w*|jam\w*|stall\w*|broken)"
)
_GOOD_VERB = r"(?:work\w*|connect\w*|print\w*|load\w*|start\w*|open\w*|respond\w*|boot\w*)"

NOT_TRIED = [
    r"\b(i'll|i will|will|i'm going to|going to|gonna|let me)\s+(try|do|check|test)\b",
    r"(?:\bnot|n't)\s+(?:yet\s+|even\s+|really\s+)?(?:tried|try|had (?:a |the |any )?(?:chance|time)|"
    r"got(?:ten)? (?:to|around)|get (?:to|around)|been able|done)\b",
    r"\bnot yet\b",
    r"\b(?:haven't|have not)$",
    r"^no,? thank",
    # "I didn't change anything" is about the user, not about the fix.
    r"\bi (?:didn't|did not|haven't|have not)" + _IN_CLAUSE + r"{0,10}\b(?:change|changed|do|done|touch|touched)\b",
]

# A sentence that opens like this adds something new. It is not a verdict on the fix.
ADDITION = r"^(?:and\s+)?(?:also|another (?:thing|problem|issue)|by the way|btw|additionally|plus|separately|on top of that)\b"

UNSURE = [
    r"\bnot sure\b", r"\b(?:don't|do not) know\b", r"\bno idea\b", r"\bcan't tell\b", r"\bhard to (?:say|tell)\b",
    r"\bmaybe\b", r"\bunsure\b",
]

FAILED_PATTERNS = [
    _NEG + _IN_CLAUSE + r"{0,25}\b(?:work\w*|help\w*|fix\w*|solv\w*|resolv\w*|better|improv\w*|difference|chang\w*)\b",
    r"\bno luck\b",
    r"\bno joy\b",
    r"\bsame (?:problem|issue|thing|error|result)\b",
    r"\bno (?:change|difference|improvement|effect|good|use)\b",
    r"\bworse\b",
    r"\b(?:it|that|this|the fix)\s+(?:has\s+|just\s+)?failed\b",
    r"^failed\b",
    r"\bno longer\s+" + _GOOD_VERB + r"\b",
    r"\bnothing (?:changed|happened|different)\b",
    r"\b(?:did|does|changed)\s+nothing\b",
    r"n't\s+(?:do|did|done|change|changed)\s+anything\b",
    # The problem came back: "worked at first", "then it dropped again".
    r"\bat first\b",
    r"\bbut (?:not )?now\b",
    r"\bthen\b" + _IN_CLAUSE + r"{0,30}\b(?:again|stopped|dropped|crash\w*|froze|fail\w*|slow\w*|same)\b",
    r"\b" + _BAD + r"\s+again\b",
    r"\bcame back\b",
]
STILL = r"\bstill\b"
STILL_FINE = r"\bstill\s+(?:works?|working|fine|ok|okay|good|running|stable)\b"

WORKED_PATTERNS = [
    r"\bworked\b",
    r"\bworks\b",
    r"\b(?:is|it's|its|are|all|now|everything's|everything is)\s+working\b",
    r"\bwork(?:ing)?\s+(?:now|again|fine|well|properly|perfectly|great)\b",
    r"\bfixed\b", r"\bsolved\b", r"\bresolved\b", r"\bsorted\b", r"\ball good\b", r"\bthat did it\b",
    r"\bdid the trick\b", r"\bback to normal\b",
    r"\b(?:fine|ok|okay|better|faster|good) now\b",
    r"\b(?:is|it's|its|are|everything's|all)\s+(?:fine|ok|okay|good|great|perfect)\b",
    r"\b(?:has|have) been\s+(?:fine|ok|okay|good|stable|working)\b",
    r"\bhelped\b",
    r"\bmuch (?:better|faster)\b",
    r"\bno (?:more|longer)\b" + _IN_CLAUSE + r"{0,15}\b" + _BAD + r"\b",
    r"\bno (?:problems?|issues?|errors?|trouble|drops?|crashes?)\b",
    _NEG + _IN_CLAUSE + r"{0,25}\b" + _BAD + r"\b" + _IN_CLAUSE + r"{0,25}\b(?:anymore|any more|any longer|since|now)\b",
    STILL_FINE,
]

# Words that make a success statement uncertain: the agent asks again.
HEDGES = [
    r"\bnot really\b", r"\bsort of\b", r"\bkind of\b", r"\bpartly\b", r"\bpartially\b", r"\bsometimes\b",
    r"\ba (?:bit|little)\b", r"\balmost\b", r"\bonly (?:when|if|sometimes)\b",
    r"\bfor a (?:while|bit|moment|minute|second)\b",
]

# A bare "yes" or "no" is a verdict only as a short answer (three words at
# most). "Yes, I have a question about step 2" must not close the case.
SHORT_YES = [r"^(?:yes|yep|yeah|yup)\b"]
SHORT_NO = [r"^(?:no|nope|nah)\b", r"^not really\b"]
SHORT_ANSWER_WORDS = 3


def _sentences(text: str) -> List[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?;])\s+", text) if part.strip()]


def sentence_outcome(sentence: str) -> Optional[FixOutcome]:
    """What one sentence says about the pending fix, or None if it says nothing clear."""
    text = sentence.strip()
    if not text or text.endswith("?"):
        return None
    text = text.rstrip(" .!;,")
    if re.match(ADDITION, text, re.IGNORECASE):
        return None
    if _matches_any(NOT_TRIED, text):
        return None
    unsure = _matches_any(UNSURE, text)
    core = text
    if unsure:
        for pattern in UNSURE:  # "not sure if it worked" must not count as "not ... worked"
            core = re.sub(pattern, " ", core, flags=re.IGNORECASE)
    still_broken = re.search(STILL, core, re.IGNORECASE) and not re.search(STILL_FINE, core, re.IGNORECASE)
    if _matches_any(FAILED_PATTERNS, core) or still_broken:
        return FixOutcome.FAILED
    if unsure:
        return None
    if _matches_any(WORKED_PATTERNS, core):
        return None if _matches_any(HEDGES, core) else FixOutcome.WORKED
    core = core.strip()
    if len(core.split()) <= SHORT_ANSWER_WORDS:
        if _matches_any(SHORT_YES, core):
            return FixOutcome.WORKED
        if _matches_any(SHORT_NO, core):
            return FixOutcome.FAILED
    return None


def is_outcome_only(text: str) -> bool:
    """True when every sentence of the message reports how the pending fix went."""
    sentences = _sentences(text)
    return bool(sentences) and all(sentence_outcome(sentence) is not None for sentence in sentences)


def matches_out_of_scope(text: str) -> bool:
    return _matches_any(OUT_OF_SCOPE_PATTERNS, text)


def detect_outcome(text: str) -> Optional[FixOutcome]:
    """Read whether the pending fix worked. Sentences that disagree give no outcome."""
    outcomes = {outcome for outcome in map(sentence_outcome, _sentences(text)) if outcome is not None}
    return outcomes.pop() if len(outcomes) == 1 else None


# --- fixes the user already tried on their own ------------------------------
#
# "I already restarted the router", "we reinstalled the printer", "tried to
# flush the DNS". A plain "I tried that" is not one of these: it refers to the
# fix the agent suggested, and is read as a report on that fix instead.

_DONE = (
    r"(?:restarted|restarting|rebooted|rebooting|flushed|flushing|cleared|clearing|closed|closing|"
    r"reinstalled|reinstalling|updated|updating|reset|resetting|reconnected|reconnecting|deleted|deleting|"
    r"disabled|disabling|removed|removing|repaired|repairing|forgot|forgetting|rejoined|rejoining|"
    r"cleaned|cleaning|freed|freeing|turned|turning|switched|switching|ran|running|unplugged|changed)"
)
ATTEMPT_PATTERNS = [
    r"\b(?:i|we)(?:'ve| have| had)?\s+(?:(?:already|just|also|even)\s+)*(?:tried\s+)?" + _DONE + r"\b",
    r"\balready\s+(?:tried\s+)?" + _DONE + r"\b",
    r"\btried\s+(?:to\s+)?(?:restart|reboot|flush|clear|close|reinstall|update|reset|reconnect|delete|disable|"
    r"remove|repair|forget|rejoin|clean|free|turn|switch|run|unplug|change)\w*\b",
]


def _attempt_start(sentence: str) -> Optional[int]:
    """Where in the sentence the user starts saying what they already tried, or None."""
    starts = [
        match.start()
        for pattern in ATTEMPT_PATTERNS
        for match in [re.search(pattern, sentence, re.IGNORECASE)]
        if match is not None
    ]
    return min(starts) if starts else None


def tried_statements(text: str) -> List[str]:
    """The parts of a message that say what the user has already tried themselves."""
    found: List[str] = []
    for sentence in _sentences(text):
        if sentence.endswith("?"):
            continue
        start = _attempt_start(sentence)
        if start is not None:
            found.append(_clip(sentence[start:].strip(" .!;,"), 200))
    return found


def has_attempt_cue(text: str) -> bool:
    return any(_attempt_start(sentence) is not None for sentence in _sentences(text))


def _before_attempt(sentence: str) -> str:
    """The sentence up to the point where an attempt statement starts ("The wifi drops and I already...")."""
    start = _attempt_start(sentence)
    if start is None:
        return sentence
    return re.sub(r"[\s,;]*\b(?:and|but|so|also)?\s*$", "", sentence[:start], flags=re.IGNORECASE)


# --- symptoms --------------------------------------------------------------

PROBLEM_CUES = re.compile(
    r"\b(not working|doesn'?t work|isn'?t working|stopped working|can'?t|cannot|won'?t|unable|fail\w*|"
    r"error\w*|broken|keeps?|drop(s|ping|ped)?|stuck|problem\w*|issue\w*|down)\b",
    re.IGNORECASE,
)
GREETING = re.compile(r"^(hi|hello|hey|good (morning|afternoon|evening))\b[\s,!.]*", re.IGNORECASE)
HELP_ONLY = re.compile(
    r"^((can|could|would) you (please )?help( me)?|i need (some )?help|help( me)?)( please)?$", re.IGNORECASE
)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _strip_greeting(text: str) -> str:
    return GREETING.sub("", text).strip(" .!?;,")


def symptom_sentences(text: str, pending_fix: bool) -> List[str]:
    """Pick the sentences that describe a problem.

    While a fix is waiting for its result, a sentence is only a new symptom
    if it names a known problem area, is not a question about the fix, and
    is not itself a report of how the fix went.
    """
    found: List[str] = []
    for sentence in _sentences(text):
        # What the user already tried is stored as an attempt, not as a symptom.
        described = _before_attempt(sentence)
        cleaned = _strip_greeting(described)
        if len(cleaned.split()) < 2:
            continue
        if _matches_any(SUMMARY_PATTERNS, cleaned):
            continue
        has_keyword = bool(category_hits(cleaned))
        if pending_fix:
            if sentence.endswith("?") or not has_keyword or sentence_outcome(described) is not None:
                continue
        elif not (has_keyword or PROBLEM_CUES.search(cleaned)):
            continue
        found.append(_clip(cleaned, 200))
    return found


def unclassified_description(text: str) -> Optional[str]:
    """The parts of a message that describe something, when no keyword matched.

    The message is cut at punctuation. A part is kept if it has at least four
    words and is not just a device ID, an operating system or a plea for help.
    So "My machine takes ages, it is DEV-1002" keeps the first part only.
    """
    parts = [part.strip() for part in re.split(r"[,.;!?]+", _strip_greeting(text))]
    kept = [
        part
        for part in parts
        if len(part.split()) >= 4
        and not DEVICE_RE.search(part)
        and find_os(part) is None
        and not HELP_ONLY.match(part)
        and _attempt_start(part) is None
    ]
    return _clip(", ".join(kept), 200) if kept else None


def extract_with_rules(text: str, case: CaseFile) -> Facts:
    if _matches_any(OUT_OF_SCOPE_PATTERNS, text):
        return Facts(intent=Intent.OUT_OF_SCOPE)
    if _matches_any(SUMMARY_PATTERNS, text):
        return Facts(intent=Intent.ASK_SUMMARY)

    pending = case.pending_fix is not None
    device_id = find_device_id(text)
    symptoms = symptom_sentences(text, pending)

    # The case has no description of the problem yet and this message uses
    # none of the known keywords. Keep what the user wrote anyway, so the
    # agent never asks the same question again for an answer it threw away.
    if not symptoms and not pending and not case.symptoms:
        description = unclassified_description(text)
        if description:
            symptoms = [description]

    category = classify(text)
    attempts = tried_statements(text)
    return Facts(
        device_id=device_id,
        os=find_os(text),
        category=category,
        symptoms=symptoms,
        tried_before=attempts,
        fix_outcome=outcome_for_pending_fix(text, case, attempts) if pending else None,
        intent=Intent.TROUBLESHOOT,
    )


def outcome_for_pending_fix(text: str, case: CaseFile, attempts: List[str]) -> Optional[FixOutcome]:
    """Whether the pending fix worked, ignoring what is said about other fixes.

    "I already restarted the router and it did not help" is about the router,
    not about the fix the agent suggested, so no verdict is read from it. If
    the statement describes the pending fix itself, it is a verdict.
    """
    pending = case.pending_fix
    if pending is None:
        return None
    if not attempts:
        return detect_outcome(text)
    category = case.category.value if case.category else None
    about_pending = any(
        fix_id == pending.fix_id
        for statement in attempts
        for fix_id, _ in fix_catalog.describe_attempts(statement, category)
    )
    if about_pending:
        return detect_outcome(text)
    others = [sentence for sentence in _sentences(text) if _attempt_start(sentence) is None]
    return detect_outcome(" ".join(others)) if others else None
