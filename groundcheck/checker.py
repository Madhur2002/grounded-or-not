"""Which claims in an AI answer does a reference document support?

The approach is deliberately simple and deterministic (no model, no API):

1. Split the reference into sentences and the answer into claims.
2. Reduce each piece of text to a "bag": its content words (lower-cased,
   roughly stemmed, stop words dropped), its numbers and currencies, whether
   it is negated, and any words that limit its scope ("unused", "most",
   "members", "only").
3. For each claim, find the evidence that covers the most of the claim's
   words: one reference sentence, or two together. Rare words count for
   more than common ones (IDF weighting), so "store credit" matters more
   than "return" in a returns policy.
4. Turn that coverage into a verdict, then run the checks word overlap
   misses: a different number, a negation on one side only, "all" where the
   reference says "most", a narrowed range, a condition the answer dropped,
   and a reference that says both things.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

# Verdicts for one claim.
SUPPORTED = "supported"
PARTIAL = "partial"
UNSUPPORTED = "unsupported"
CONTRADICTED = "contradicted"

# Verdicts for a whole answer.
GROUNDED = "grounded"
PARTLY_GROUNDED = "partly grounded"
UNGROUNDED = "ungrounded"
CONTRADICTS = "contradicts reference"
OFF_TOPIC = "off topic"
NO_CLAIMS = "no claims"

# Share of a claim's (weighted) words the evidence must contain.
SUPPORTED_AT = 0.8
PARTIAL_AT = 0.5
# If no claim gets even this close to the reference, the answer is about
# something else entirely.
OFF_TOPIC_BELOW = 0.3
# Each sentence in a two-sentence piece of evidence must bring this many of
# the claim's words that the other sentence doesn't.
PAIR_MIN_TERMS = 2
# A second reference sentence this close to the claim, with the opposite
# negation, means the reference contradicts itself.
CONFLICT_AT = 0.95

STOPWORDS = frozenset(
    """
    a an the and or but if so as than then that this these those there here
    is are was were be been being am do does did done have has had
    will would shall should can could may might must need needs
    i me my we us our you your yours he him his she her it its they them their
    to of in on at by for from with within into onto about after before up out over
    all any some most more much many each every such only unless except provided
    just also very really usually please yes sure ok okay
    what which who whom whose when where why how
    get gets got getting
    hope helps thanks thank glad happy
    """.split()
)

NEGATIONS = frozenset({"not", "no", "never", "none", "nor", "neither", "non", "without"})

# Single words that carry their own negation: read as "not <base>".
NEGATED_WORDS = {
    "unavailable": "available", "unable": "able", "ineligible": "eligible",
    "nonrefundable": "refundable", "unacceptable": "acceptable",
    "invalid": "valid", "impossible": "possible", "disallowed": "allowed",
}

# Words that limit who or what a statement covers. If the reference uses one
# and the answer leaves it out, the answer promises more than the policy.
QUALIFIER_WORDS = """
    only unless except if provided eligible member members
    unused unopened unworn undamaged unwashed sealed new original
""".split()

# "all items" where the reference says "most items" is a contradiction.
UNIVERSAL = frozenset("all any every everything anything always everyone everybody".split())
LIMITED = frozenset("most some certain select many".split())

NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "fourteen": "14", "fifteen": "15",
    "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50",
    "sixty": "60", "ninety": "90", "hundred": "100",
}

CONTRACTIONS = [
    (r"\bcan't\b", "can not"),
    (r"\bwon't\b", "will not"),
    (r"\bcannot\b", "can not"),
    (r"n't\b", " not"),
    (r"'ll\b", " will"),
    (r"'re\b", " are"),
    (r"'ve\b", " have"),
    (r"'d\b", " would"),
    (r"'m\b", " am"),
    (r"'s\b", ""),
]

CURRENCY = "$€£¥"
TOKEN = re.compile(r"[$€£¥]?\d+(?:\.\d+)?|[a-z]+")
RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*[$€£¥]?(\d+(?:\.\d+)?)")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9$€£¥\"'(])")
LIST_MARKER = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
CLAUSE_BREAK = re.compile(r";\s+|,\s+(?:and|but|while|although|though)\s+", re.IGNORECASE)


# --------------------------------------------------------------------------
# Text -> bag of terms
# --------------------------------------------------------------------------

def stem(word: str) -> str:
    """A crude suffix stripper: enough that 'refunds', 'refunded' and
    'refundable' all become 'refund'. It only needs to be consistent."""
    if len(word) <= 3:
        return word
    if word.endswith(("ies", "ied")):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    for suffix in ("able", "ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            # shipp -> ship, but keep process, install, buzz
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


QUALIFIER_STEMS = frozenset(stem(w) for w in QUALIFIER_WORDS)


def canonical_number(token: str) -> str:
    """Exact, so $1,234,567 and $1,234,568 stay different: '5.00' -> '5'."""
    return format(Decimal(token).normalize(), "f")


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    for pattern, replacement in CONTRACTIONS:
        text = re.sub(pattern, replacement, text)
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 1,000 -> 1000


@dataclass
class Bag:
    terms: Dict[str, str]                     # stem -> first surface word, for messages
    numbers: FrozenSet[str] = frozenset()
    negated: bool = False
    currencies: FrozenSet[str] = frozenset()
    ranges: FrozenSet[Tuple[str, str]] = frozenset()
    qualifiers: Dict[str, str] = field(default_factory=dict)   # stem -> surface word
    quantifiers: FrozenSet[str] = frozenset()

    @property
    def empty(self) -> bool:
        return not self.terms and not self.numbers

    def __or__(self, other: "Bag") -> "Bag":
        return Bag({**other.terms, **self.terms},
                   self.numbers | other.numbers,
                   self.negated or other.negated,
                   self.currencies | other.currencies,
                   self.ranges | other.ranges,
                   {**other.qualifiers, **self.qualifiers},
                   self.quantifiers | other.quantifiers)


def bag(text: str) -> Bag:
    text = _normalise(text)
    terms: Dict[str, str] = {}
    qualifiers: Dict[str, str] = {}
    numbers, currencies, quantifiers = set(), set(), set()
    negated = False
    for word in TOKEN.findall(text):
        word = NUMBER_WORDS.get(word, word)
        if word[0] in CURRENCY:
            currencies.add(word[0])
            word = word[1:]
        if word[0].isdigit():
            numbers.add(canonical_number(word))
            continue
        if word in NEGATED_WORDS:
            negated, word = True, NEGATED_WORDS[word]
        if word in NEGATIONS:
            negated = True
            continue
        if word in UNIVERSAL or word in LIMITED:
            quantifiers.add(word)
        s = stem(word)
        if s in QUALIFIER_STEMS:
            qualifiers.setdefault(s, word)
        if word not in STOPWORDS:
            terms.setdefault(s, word)
    ranges = {(canonical_number(a), canonical_number(b)) for a, b in RANGE.findall(text)}
    return Bag(terms, frozenset(numbers), negated, frozenset(currencies),
               frozenset(ranges), qualifiers, frozenset(quantifiers))


# --------------------------------------------------------------------------
# Splitting
# --------------------------------------------------------------------------

def split_sentences(text: str) -> List[str]:
    sentences = []
    for line in text.splitlines():
        line = LIST_MARKER.sub("", line).strip()
        if line:
            sentences.extend(s.strip() for s in SENTENCE_END.split(line) if s.strip())
    return sentences


def statements(text: str) -> List[str]:
    """Sentences that assert something. A question ("Is pickup free?", an
    FAQ heading) asserts nothing, so it is neither evidence nor a claim."""
    return [s for s in split_sentences(text) if not s.endswith("?")]


def split_claims(answer: str) -> List[str]:
    """Statements, further split at ';' and ', and' / ', but' so that one
    sentence carrying two facts is judged as two claims. Pieces with no
    content at all ("Yes!", "Hope that helps!") are dropped."""
    claims = []
    for sentence in statements(answer):
        for piece in CLAUSE_BREAK.split(sentence):
            piece = piece.strip(" ,;")
            if piece and not bag(piece).empty:
                claims.append(piece)
    return claims


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------

@dataclass
class ClaimResult:
    claim: str
    verdict: str
    score: float                 # weighted share of the claim's words found
    evidence: List[str]          # the reference sentence(s) it was judged against
    reason: str


@dataclass
class Report:
    overall: str
    claims: List[ClaimResult]
    missing_facts: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "overall": self.overall,
            "claims": [vars(c) for c in self.claims],
            "missing_facts": self.missing_facts,
        }


class Reference:
    def __init__(self, text: str):
        self.sentences = statements(text)
        self.bags = [bag(s) for s in self.sentences]
        n = len(self.bags)
        doc_freq = Counter(t for b in self.bags for t in b.terms)
        self._idf = {t: math.log((n + 1) / (df + 1)) + 1 for t, df in doc_freq.items()}
        self._unseen = math.log(n + 1) + 1   # a word the reference never uses

    def weight(self, term: str) -> float:
        return self._idf.get(term, self._unseen)

    def coverage(self, wanted: Iterable[str], have: Iterable[str]) -> float:
        wanted, have = set(wanted), set(have)
        total = sum(self.weight(t) for t in wanted)
        if total == 0:
            return 0.0
        return sum(self.weight(t) for t in wanted & have) / total

    def candidates(self, claim: Bag):
        """Evidence to try: each sentence alone, and pairs of sentences.

        Pairs exist because one answer sentence often merges two policy
        lines. A pair only counts if each sentence brings at least
        PAIR_MIN_TERMS claim words the other lacks; otherwise a sentence
        sharing one stray word (say "fee") gets pulled in and its negation
        or numbers leak into the verdict.
        """
        covered = [set(claim.terms) & set(b.terms) for b in self.bags]
        for i, b in enumerate(self.bags):
            yield (i,), b
        useful = [i for i, c in enumerate(covered) if len(c) >= PAIR_MIN_TERMS]
        for i, j in combinations(useful, 2):
            if (len(covered[i] - covered[j]) >= PAIR_MIN_TERMS
                    and len(covered[j] - covered[i]) >= PAIR_MIN_TERMS):
                yield (i, j), self.bags[i] | self.bags[j]

    def best_evidence(self, claim: Bag):
        def key(candidate):
            indices, ev = candidate
            return (round(self.coverage(claim.terms, ev.terms), 6),
                    len(claim.numbers & ev.numbers),
                    ev.negated == claim.negated,   # on a tie, the agreeing sentence
                    -len(indices))                 # and one sentence over two
        indices, ev = max(self.candidates(claim), key=key)
        return indices, ev, self.coverage(claim.terms, ev.terms)

    def conflicting(self, claim: Bag) -> Optional[str]:
        """A sentence that says the same thing with the opposite negation."""
        for sentence, b in zip(self.sentences, self.bags):
            if (b.negated != claim.negated and claim.numbers <= b.numbers
                    and self.coverage(claim.terms, b.terms) >= CONFLICT_AT):
                return sentence
        return None


def _judge(ref: Reference, claim: Bag, ev: Bag, score: float) -> Tuple[str, str]:
    missing = [claim.terms[t] for t in claim.terms if t not in ev.terms]
    if score < PARTIAL_AT:
        return UNSUPPORTED, "no part of the reference says most of this" + (
            f" (not in reference: {', '.join(missing)})" if missing else "")

    # Contradictions first: they are the most serious finding, so a claim
    # that flips a negation AND invents a figure is reported as contradicted.
    extra = sorted(claim.numbers - ev.numbers)
    if extra and ev.numbers:
        if score >= SUPPORTED_AT:
            return CONTRADICTED, (f"answer says {', '.join(extra)}; "
                                  f"reference says {', '.join(sorted(ev.numbers))}")
        # A different figure on a loose match is likely about something else
        # (standard vs express shipping), so don't call it a contradiction.
        return UNSUPPORTED, (f"answer says {', '.join(extra)}, and only part of the claim "
                             f"matches a reference line that says {', '.join(sorted(ev.numbers))}")
    if claim.currencies and ev.currencies and not claim.currencies <= ev.currencies:
        return UNSUPPORTED, (f"answer uses {''.join(sorted(claim.currencies))}; "
                             f"reference uses {''.join(sorted(ev.currencies))}")
    if claim.negated != ev.negated:
        side = "answer" if claim.negated else "reference"
        return CONTRADICTED, f"same topic, but only the {side} is negated"
    widened = claim.quantifiers & UNIVERSAL
    limited = ev.quantifiers & LIMITED
    if widened and limited:
        return CONTRADICTED, (f"answer says '{sorted(widened)[0]}'; "
                              f"reference says '{sorted(limited)[0]}'")
    if extra:
        return UNSUPPORTED, f"the reference gives no figure here; answer says {', '.join(extra)}"
    for low, high in ev.ranges:
        if (low in claim.numbers) != (high in claim.numbers):
            given = low if low in claim.numbers else high
            return UNSUPPORTED, f"reference gives a range, {low}-{high}; answer gives only {given}"
    if score < SUPPORTED_AT:
        return PARTIAL, f"partly in the reference; not in reference: {', '.join(missing)}"

    dropped = [w for s, w in ev.qualifiers.items() if s not in claim.qualifiers]
    dropped += sorted((ev.quantifiers & LIMITED) - claim.quantifiers)
    if dropped:
        return PARTIAL, f"leaves out a condition the reference sets: {', '.join(dropped)}"
    other = ref.conflicting(claim)
    if other:
        return UNSUPPORTED, f"the reference says both this and the opposite: \"{other}\""
    return SUPPORTED, "the reference says this"


def _overall(results: List[ClaimResult]) -> str:
    if not results:
        return NO_CLAIMS
    verdicts = [r.verdict for r in results]
    if all(r.score < OFF_TOPIC_BELOW for r in results):
        return OFF_TOPIC
    if CONTRADICTED in verdicts:
        return CONTRADICTS
    if all(v == SUPPORTED for v in verdicts):
        return GROUNDED
    if SUPPORTED in verdicts or PARTIAL in verdicts:
        return PARTLY_GROUNDED
    return UNGROUNDED


def _states(ref: Reference, claim: Bag, fact: Bag) -> bool:
    """Does this one claim state the fact: same words, figures and negation?"""
    return (ref.coverage(fact.terms, claim.terms) >= SUPPORTED_AT
            and fact.numbers <= claim.numbers
            and fact.negated == claim.negated)


def check(reference: str, answer: str, required_facts: Iterable[str] = ()) -> Report:
    """Judge every claim in `answer` against `reference`.

    `required_facts` (optional) are short statements the answer should
    contain; any no single claim states are listed in `missing_facts`.
    """
    ref = Reference(reference)
    results, claim_bags = [], []
    for claim_text in split_claims(answer):
        claim = bag(claim_text)
        claim_bags.append(claim)
        if ref.bags:
            indices, ev, score = ref.best_evidence(claim)
        else:
            indices, ev, score = (), bag(""), 0.0
        verdict, reason = _judge(ref, claim, ev, score)
        results.append(ClaimResult(claim_text, verdict, round(score, 2),
                                   [ref.sentences[i] for i in indices], reason))

    missing = [fact for fact in required_facts
               if not any(_states(ref, c, bag(fact)) for c in claim_bags)]
    return Report(_overall(results), results, missing)
