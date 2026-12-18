# Grounded or not

A small checker for a support assistant's answers: give it a reference
document (the policy) and an AI answer, and it says, for each claim in the
answer, whether the document **supports**, **partly supports**, **does not
support**, or **contradicts** it. It can also flag required facts the answer
left out.

**Try it in your browser:** https://madhur2002.github.io/grounded-or-not/ (runs this
same Python code in the page; nothing to install).

Python 3.9+, standard library only. No API keys, no installs. (Tested locally on 3.9; CI runs 3.10 and the latest 3.x.)

## Run it

```bash
python3 -m unittest -v
```

That runs 31 tests, including every labelled case in [`cases/`](cases/).
To see what the checker says about each case, with accuracy and a confusion
matrix:

```bash
python3 -m groundcheck --cases cases/cases.json cases/second_set.json
```

Add `-q` to print only failures, known limitations and the totals.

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

All of it is in [`groundcheck/checker.py`](groundcheck/checker.py).

1. **Split.** The reference becomes sentences. The answer becomes claims:
   sentences, further split at `;`, `, and`, `, but`, so "shipping is free,
   and refunds take 5-7 days" is two claims. Questions are skipped on both
   sides: "Is pickup free?" in an FAQ asserts nothing. So is filler like
   "Hope that helps".
2. **Normalise.** Each piece becomes a bag of:
   - content words, lower-cased and crudely stemmed so *refunds / refunded /
     refundable* match, with stop words dropped;
   - numbers, exactly (*thirty* = *30*, *$5.00* = *$5*, *1,234,567* ≠
     *1,234,568*), with their currency and any range (*5-7*);
   - whether it is negated (*not, no, never, can't, non-, without,
     unavailable, ineligible*);
   - words that limit its scope: conditions (*unused, unopened, original,
     members, only, unless*) and quantifiers (*all* vs *most*).
3. **Find evidence.** For each claim, find the reference sentence, or pair
   of sentences, that contains the largest share of the claim's words.
   Words are weighted by IDF across the reference, so a word the policy never
   uses ("store credit") costs more than one it uses everywhere ("return").
4. **Judge**, in this order, most serious first:

   | Check | Verdict | Example |
   |---|---|---|
   | Under half the claim is in the reference | unsupported | "Store credit with a 10% bonus" |
   | A different number on a close match | contradicted | 10 days vs 5-7 days |
   | A different number on a loose match | unsupported | "standard shipping $5" vs "express shipping $10" |
   | A different currency | unsupported | €4 vs $4 |
   | Negated on one side only | contradicted | "can be refunded" vs "not refundable" |
   | "all" where the reference says "most" | contradicted | "return all items" |
   | A figure the reference never gives | unsupported | "within 3 days" |
   | Only one end of a range | unsupported | "within 5 days" vs "5-7 days" |
   | 50-80% of the claim is in the reference | partial | "free for everyone" |
   | Drops a condition the reference sets | partial | "return items" vs "return **unused** items" |
   | The reference says both this and the opposite | unsupported | "Returns are free. Returns are not free." |
   | Otherwise | supported | |

The whole answer then gets one overall label: grounded, partly grounded,
ungrounded, contradicts reference, or off topic (no claim even 0.3 close).

## The cases

The labels are what I think the right answer is. They were written before
running the checker on them, so the tests measure the checker instead of
repeating its output.

**[`cases/cases.json`](cases/cases.json)**: whole answers against one
returns policy, [`policy.txt`](cases/policy.txt).

| Case | What it tests | Label |
|---|---|---|
| `supported` | Restates the policy; one sentence merges two policy lines | grounded |
| `not-supported` | On topic, but invents retail stores and a store-credit bonus | ungrounded |
| `in-between` | Two true claims; one drops a condition ("free for everyone", really members only) | partly grounded |
| `contradicts` | Negation flipped; wrong number of days | contradicts |
| `no-receipt` | "without a receipt" vs "receipt required" | contradicts |
| `off-topic` | About hiking boots | off topic |
| `missing-facts` | True, but leaves out the receipt and packaging rules | grounded, 2 missing |
| `members-and-non-members` | "non-members" vs "who are not members": both negated, so they agree | grounded |
| `members-pay-fee` | Drops the "not" from the fee rule | contradicts |
| `number-words` | "thirty days" vs "30 days" | grounded |
| `narrowed-range` | "within 5 days" vs 5-7 | ungrounded |
| `all-vs-most` | "return all items" vs "most items" | contradicts |
| `dropped-condition` | "original packaging" without "unused" | partly grounded |

**[`cases/second_set.json`](cases/second_set.json)**: 31 short
single-claim cases in a different style, each with its own one- or two-line
policy: rewordings, prices, currencies, FAQ questions, a policy that
contradicts itself, and ten contradictions.

Cases flagged `known_limitation` carry the right label and the checker gets
them wrong (see below). A test asserts they are *still* wrong, so a change
that fixes one is noticed and the case becomes a normal one. That happened
twice: `narrowed-range` and `all-vs-most` started as known limitations.

## How I checked my work

**Results now** (every case, known limitations included):

| | Claims right | False approvals | "Supported" precision / recall |
|---|---|---|---|
| `cases.json` | 19/22 (86%) | 0/12 | 100% / 80% |
| `second_set.json` | 27/31 (87%) | 0/21 | 100% / 80% |

A *false approval* is a claim marked supported when the policy doesn't back
it. It is the costliest mistake for a support team, so a test holds it at
zero for every case.

**How it got there:**

- **Labels first.** Cases were labelled before running, then compared.
- **First run: 9 of 10 cases passed.** `number-words` failed, but not on
  the number: I had also written "send back" for "return", so the case was
  testing two things. I rewrote it to test only number words and kept the
  "send back" phrasing as its own known limitation (`limit-synonym`).
- **A pass for the wrong reason.** `limit-antonym` came out right only
  because an unrelated sentence that shares the word "fee" was paired in,
  and its "not" leaked into the verdict. I fixed pairing so each sentence in
  a pair must bring at least two of the claim's words. The case went back to
  failing, honestly.
- **Contradictions outrank unknown figures.** "Gift cards can be refunded
  within 30 days" used to come out *unsupported* (unknown figure) instead of
  *contradicted*.
- **The second set found what mine missed.** It was written separately, in a
  different style, and I ran it before changing anything. The checker got
  **19/31 with 6 false approvals**: it approved answers that drop a
  condition ("return shoes" vs "return **unused** shoes"), use another
  currency, or rely on an FAQ question or a self-contradicting policy. I
  added a check for each, plus exact numbers (1,234,567 and 1,234,568 used
  to compare equal) and *unavailable*-style negations. Result: **27/31, 0
  false approvals**. On `cases.json` the same changes took it from 16/22
  with 3 false approvals to 19/22 with none. Because those cases shaped the
  fixes, they are no longer unseen data; see "One thing I'd change".
- **Checked the tests can fail.** I switched off each rule in turn (12 in
  all, including pairing and negation); every time, between 1 and 10 tests
  failed, and all passed again once restored.

## Where it gets it wrong

Each of these is a `known_limitation` case with the right label and the
checker's wrong answer:

- **Paraphrase** (`limit-paraphrase`): "you'll get your money back on the card
  you paid with" means "refunds go to the original payment method" but shares
  almost no words with it, so it comes out *unsupported*.
- **Synonyms** (`limit-synonym`, `no-charge-synonym`, `free-of-charge`):
  "send back" for "return", "no charge" or "free of charge" for "free". True
  claims marked partial or unsupported.
- **Antonyms** (`limit-antonym`, `prohibited-vs-accepted`): "charged a fee"
  vs "free", "prohibited" vs "accepted". No negation word to catch, so these
  are partial or unsupported, not contradicted.
- **Negation inside a condition** (`not-damaged`): policy "items that are
  **not** damaged can be returned", answer "items can be returned". It should
  be partial (a dropped condition), but negation is one flag per sentence,
  so it reads as a contradiction.

All of these fail *safe*: none approves a claim it shouldn't. They cost
recall (valid answers flagged for review), not trust.

Other weaknesses:

- **Thresholds and word lists are hand-tuned** on these cases: 0.8 / 0.5 /
  0.3, and the condition words (*unused, members, only…*). A condition word
  not on the list ("refurbished items only… in-store") would be missed.
- **Hedges and questions inside a sentence:** "gift cards *might* be
  refundable" is judged as a plain statement.
- **Numbers have no units:** "10 days" and "10%" are both just 10.
- Comparing pairs of sentences is quadratic: about 1 s for a 500-sentence
  reference, fine for a policy page, slow for a manual.

## One thing I'd change

Replace the word-overlap step with a small entailment (NLI) model, and keep
the deterministic checks (numbers, ranges, currencies, negation, dropped
conditions) as guards on top.

Overlap is the root of every remaining known failure: paraphrase, synonyms,
antonyms. An NLI cross-encoder scores *does sentence A entail / contradict
claim B* directly, and still runs locally with no paid API. The guards stay
because models are unreliable with exact figures, and these checks are cheap
and explainable.

Before switching, I'd build a **held-out set** from real support
transcripts, labelled by someone who hasn't seen the checker, and measure
both versions on it. Both sets here have now shaped the code, so they can
catch regressions but can't say how well it does on new answers.

## Layout

```
groundcheck/checker.py    splitting, normalising, matching, verdicts
groundcheck/evaluate.py   loads labelled cases, compares with labels, metrics
groundcheck/__main__.py   the CLI
cases/policy.txt          the reference document (a made-up returns policy)
cases/cases.json          whole-answer cases against policy.txt
cases/second_set.json     short single-claim cases, each with its own policy
tests/                    unit tests and the case runner
web/index.html            browser demo: runs this checker in the page (Pyodide)
```
