"""Which claims in an AI answer does a reference document support?

The approach is deliberately simple and deterministic (no model, no API):

1. Split the reference into sentences and the answer into claims.
2. Reduce each piece of text to a "bag": its content words (lower-cased,
   roughly stemmed, stop words dropped), its numbers, and whether it is
   negated.
3. For each claim, find the evidence that covers the most of the claim's
   words: one reference sentence, or two together. Rare words count for
   more than common ones (IDF weighting), so "store credit" matters more
   than "return" in a returns policy.
4. Turn that coverage into a verdict, then run the two checks word overlap
   misses: a number that differs from the evidence, and a negation on one
   side only. Both turn a good match into a contradiction.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from typing import Dict, FrozenSet, Iterable, List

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

STOPWORDS = frozenset(
    """
    a an the and or but if so as than then that this these those there here
    is are was were be been being am do does did done have has had
    will would shall should can could may might must need needs
    i me my we us our you your yours he him his she her it its they them their
    to of in on at by for from with within into onto about after before up out over
    all any some most more much many each every such
    just also very really usually please yes sure ok okay
    what which who whom whose when where why how
    get gets got getting
    hope helps thanks thank glad happy
    """.split()
)

NEGATIONS = frozenset({"not", "no", "never", "none", "nor", "neither", "non", "without"})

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

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9$\"'(])")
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


def _canonical_number(token: str) -> str:
    return "%g" % float(token)  # "5.00" -> "5", "6.95" -> "6.95"


def _words(text: str) -> List[str]:
    text = text.lower().replace("’", "'")
    for pattern, replacement in CONTRACTIONS:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 1,000 -> 1000
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+", text)


@dataclass
class Bag:
    terms: Dict[str, str]          # stem -> first surface word, for messages
    numbers: FrozenSet[str]
    negated: bool

    @property
    def empty(self) -> bool:
        return not self.terms and not self.numbers

    def __or__(self, other: "Bag") -> "Bag":
        return Bag({**other.terms, **self.terms}, self.numbers | other.numbers,
                   self.negated or other.negated)


def bag(text: str) -> Bag:
    terms: Dict[str, str] = {}
    numbers = set()
    negated = False
    for word in _words(text):
        word = NUMBER_WORDS.get(word, word)
        if word[0].isdigit():
            numbers.add(_canonical_number(word))
        elif word in NEGATIONS:
            negated = True
        elif word not in STOPWORDS:
            terms.setdefault(stem(word), word)
    return Bag(terms, frozenset(numbers), negated)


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


def split_claims(answer: str) -> List[str]:
    """Sentences, further split at ';' and ', and' / ', but' so that one
    sentence carrying two facts is judged as two claims. Pieces with no
    content at all ("Yes!", "Hope that helps!") are dropped."""
    claims = []
    for sentence in split_sentences(answer):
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
        self.sentences = split_sentences(text)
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
        for i, j in combinations(range(len(self.bags)), 2):
            if (len(covered[i] - covered[j]) >= PAIR_MIN_TERMS
                    and len(covered[j] - covered[i]) >= PAIR_MIN_TERMS):
                yield (i, j), self.bags[i] | self.bags[j]

    def best_evidence(self, claim: Bag):
        def key(candidate):
            indices, ev = candidate
            return (round(self.coverage(claim.terms, ev.terms), 6),
                    len(claim.numbers & ev.numbers),
                    -len(indices))  # on a tie, prefer one sentence over two
        indices, ev = max(self.candidates(claim), key=key)
        return indices, ev, self.coverage(claim.terms, ev.terms)


def _judge(claim: Bag, ev: Bag, score: float):
    missing = [claim.terms[t] for t in claim.terms if t not in ev.terms]
    if score < PARTIAL_AT:
        return UNSUPPORTED, "no part of the reference says most of this" + (
            f" (not in reference: {', '.join(missing)})" if missing else "")
    # Contradictions first: they are the more serious finding, so a claim
    # that flips a negation AND invents a figure is reported as contradicted.
    extra = sorted(claim.numbers - ev.numbers)
    if extra and ev.numbers:
        return CONTRADICTED, (f"answer says {', '.join(extra)}; "
                              f"reference says {', '.join(sorted(ev.numbers))}")
    if claim.negated != ev.negated:
        side = "answer" if claim.negated else "reference"
        return CONTRADICTED, f"same topic, but only the {side} is negated"
    if extra:
        return UNSUPPORTED, f"the reference gives no figure here; answer says {', '.join(extra)}"
    if score >= SUPPORTED_AT:
        return SUPPORTED, "the reference says this"
    return PARTIAL, f"partly in the reference; not in reference: {', '.join(missing)}"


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


def check(reference: str, answer: str, required_facts: Iterable[str] = ()) -> Report:
    """Judge every claim in `answer` against `reference`.

    `required_facts` (optional) are short statements the answer should
    contain; any the answer leaves out are listed in `missing_facts`.
    """
    ref = Reference(reference)
    results = []
    for claim_text in split_claims(answer):
        claim = bag(claim_text)
        if ref.bags:
            indices, ev, score = ref.best_evidence(claim)
        else:
            indices, ev, score = (), bag(""), 0.0
        verdict, reason = _judge(claim, ev, score)
        results.append(ClaimResult(claim_text, verdict, round(score, 2),
                                   [ref.sentences[i] for i in indices], reason))

    answer_bag = bag(answer)
    missing = [fact for fact in required_facts
               if ref.coverage(bag(fact).terms, answer_bag.terms) < SUPPORTED_AT
               or not bag(fact).numbers <= answer_bag.numbers]
    return Report(_overall(results), results, missing)
