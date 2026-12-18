# Grounded or not

A small checker for a support assistant's answers: give it a reference
document (the policy) and an AI answer, and it says, for each claim in the
answer, whether the document **supports**, **partly supports**, **does not
support**, or **contradicts** it. It can also flag required facts the answer
left out.

Python 3.9+, standard library only. No API keys, no installs. (Tested locally on 3.9; CI runs 3.10 and the latest 3.x.)

## Run it

```bash
python3 -m unittest -v
```

That runs 19 tests, including every labelled case in
[`cases/cases.json`](cases/cases.json). To see what the checker says about
each case, next to its label:

```bash
python3 -m groundcheck --cases cases/cases.json
```

To check your own answer:

```bash
python3 -m groundcheck -r cases/policy.txt \
  -a "Gift cards can be refunded within 30 days. Exchanges are free and can be requested online." \
  --require "A receipt or order number is required"
```

```
Overall: contradicts reference
  [CONTRADICTED] Gift cards can be refunded within 30 days.
                 score 0.75: same topic, but only the reference is negated
                 evidence: "Gift cards are not refundable."
  [SUPPORTED   ] Exchanges are free and can be requested online.
                 score 1.00: the reference says this
                 evidence: "Exchanges for a different size or color are free and can be requested online."
  [MISSING     ] A receipt or order number is required
```

Add `--json` for machine-readable output. The exit code is 0 only when the
answer is fully grounded and nothing required is missing, so it can gate a
pipeline.

From Python: `from groundcheck import check; check(reference, answer, required_facts)`.

## How it works

All of it is in [`groundcheck/checker.py`](groundcheck/checker.py), about 300 lines.

1. **Split.** The reference becomes sentences. The answer becomes claims:
   sentences, further split at `;`, `, and`, `, but`, so "shipping is free,
   and refunds take 5-7 days" is two claims. Filler like "Yes!" or "Hope that
   helps" is dropped.
2. **Normalise.** Each piece becomes a bag: content words (lower-cased,
   crudely stemmed so *refunds/refunded/refundable* match, stop words
   dropped), numbers (*thirty* = *30*, *$6.95* = *6.95*), and whether it is
   negated (*not, no, never, can't, non-, without*).
3. **Find evidence.** For each claim, find the reference sentence, or pair
   of sentences, that contains the largest share of the claim's words.
   Words are weighted by IDF across the reference, so a word the policy never
   uses ("store credit") costs more than one it uses everywhere ("return").
4. **Judge.**
   - share below 0.5: **unsupported**
   - evidence has a different number: **contradicted** (30 days vs 14 days)
   - negated on one side only: **contradicted** (*can be refunded* vs *not refundable*)
   - number the reference never gives: **unsupported**
   - share 0.8 or more: **supported**, otherwise **partial**, listing the words
     the reference doesn't have (e.g. "not in reference: everyone")

The whole answer then gets one overall label: grounded, partly grounded,
ungrounded, contradicts reference, or off topic (no claim even 0.3 close).

## The cases

The labels in `cases/cases.json` are what I think the right answer is.
I wrote them before running the checker on them, so the tests measure the
checker instead of repeating its output.

| Case | What it tests | Label |
|---|---|---|
| `supported` | Restates the policy; one sentence merges two policy lines | grounded |
| `not-supported` | On topic, but invents retail stores and a store-credit bonus | ungrounded |
| `in-between` | Two true claims; one drops a condition ("free for everyone", really members only) | partly grounded |
| `contradicts` | Negation flipped; wrong number of days | contradicts |
| `no-receipt` | "without a receipt" vs "receipt required" | contradicts |
| `off-topic` | About hiking boots | off topic |
| `missing-facts` | True, but leaves out the receipt and packaging rules | grounded, 2 missing |
| `members-and-non-members` | "non-members" vs "who are not members", both negated so they agree | grounded |
| `members-pay-fee` | Drops the "not" from the fee rule | contradicts |
| `number-words` | "thirty days" vs "30 days" | grounded |

Five more cases, flagged `known_limitation`, carry the right label and the
checker gets them wrong (see below). A test asserts they are *still* wrong,
so if a change fixes one, the test says so and it can be promoted to a
normal case.

## How I checked my work

- **Labels first.** Cases were labelled before running, then compared.
- **First run: 9 of 10 cases passed.** `number-words` failed, but not on
  the number: I had also written "send back" for "return", so the case was
  testing two things. I rewrote it to test only number words and kept the
  "send back" phrasing as its own known limitation (`limit-synonym`).
- **A pass for the wrong reason.** `limit-antonym` ("exchanges are charged
  a fee") came out *contradicted*, which is correct, but the evidence was
  the exchange sentence plus an unrelated sentence that also says "fee" and
  happens to contain "not". It got the right answer by luck. I fixed pairing
  so each sentence in a pair must bring at least two of the claim's words.
  That case is back to failing, honestly, and a unit test guards the fix.
- **A bug found while writing this README.** "Gift cards can be refunded
  within 30 days" came out *unsupported* (unknown figure) instead of
  *contradicted*, because the number check ran before the negation check.
  Contradictions now win; there is a regression test.
- **Checked the tests can fail.** I broke the checker on purpose twice
  (allowing any sentence pair; ignoring negation). 3 and 4 tests failed
  respectively, then passed again once restored.

## Where it gets it wrong

Each of these is a case in `cases.json` with the right label and the
checker's wrong answer:

- **Paraphrase** (`limit-paraphrase`): "you'll get your money back on the card
  you paid with" means "refunds go to the original payment method" but
  shares almost no words with it: *unsupported* (even *off topic*). Word
  overlap can't see meaning.
- **Synonyms** (`limit-synonym`): "send back" for "return" drops a
  true claim to *partial*.
- **Narrowed ranges** (`limit-range`): "processed within 5 business days"
  vs the policy's 5-7. The 5 is in the evidence, so it's *supported*. It
  should be unsupported: it over-promises.
- **Antonyms** (`limit-antonym`): "charged a fee" vs "free" has no negation
  word to catch, so it's *partial*, not *contradicted*.
- **Quantifiers** (`limit-quantifier`): "return **all** items" vs "**most**
  items" comes out *supported*, because both words are stop words. This is
  the most dangerous one: it's confidently wrong in the customer's favour.

Other weaknesses:

- **Thresholds are tuned on the same cases they're tested on.** 0.8 / 0.5 /
  0.3 were set by hand on these 15 cases. Some results sit close to a line
  (`no-receipt` scores 0.55 against the 0.5 cut-off), so a nearby phrasing
  could flip. A real version needs a held-out set.
- **Negation is one flag per sentence**, not per clause, so a long sentence
  with an unrelated "not" in it can cause a false contradiction.
- Comparing every pair of sentences is quadratic: fine for a policy page,
  slow for a 500-page manual.

## One thing I'd change

Replace the word-overlap step with a small entailment (NLI) model, and keep
the deterministic number and negation checks as guards on top.

Overlap is the root of three of the five known failures (paraphrase,
synonyms, antonyms). An NLI cross-encoder scores *does sentence A entail /
contradict claim B* directly, and still runs locally with no paid API. I'd
keep retrieval (IDF, to pick the candidate sentences) and the number checks,
because models are unreliable with exact figures and these are cheap and
explainable. Before switching, I'd grow the labelled set from real support
transcripts so the change can be measured, not just assumed better.

## Layout

```
groundcheck/checker.py    splitting, normalising, matching, verdicts
groundcheck/evaluate.py   loads labelled cases, compares output with labels
groundcheck/__main__.py   the CLI
cases/policy.txt          the reference document (a made-up returns policy)
cases/cases.json          labelled cases, including known limitations
tests/                    unit tests and the case runner
```
