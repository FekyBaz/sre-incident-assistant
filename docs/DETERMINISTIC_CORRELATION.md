# Deterministic correlation: the design note

This note explains the one change that was made to the project after the
original MVP, why it was that change and not another, and what it gives up.

## What the MVP did

The original pipeline collected evidence and asked a language model for a
structured root cause:

    log -> first 2000 lines -> first 100 ERROR lines
    repo -> recent commits + the last three diffs
    all of it -> one prompt -> one InvestigationResult -> markdown report

Every conclusion in that report came from the model. The code checked that the
model's evidence IDs existed, and nothing else. Three problems came out of
running it rather than reading it:

1. **Without `LLM_API_KEY` the product does not exist.** `get_llm_service()`
   raises before any evidence is collected, and the API returned a 500.
2. **The log reader kept the first 2,000 lines and dropped the rest.** A
   4,060-line file reported `total_entries=2000` and **zero** errors, because the
   incident was at the end of the file, which is where incidents are.
3. **Nothing computed time.** Commit timestamps and log timestamps were both in
   the prompt and neither was ever compared. "The deploy was five minutes before
   the first error" is the whole answer at 03:00, and the tool did not state it.

There was also a small real bug: `get_commit_diff` joined per-file patches with a
literal backslash-n instead of a newline, so the diff text handed to the model had
file headers glued to their first hunk line.

## The change

The investigation now runs deterministically first:

    log -> every line -> templates -> per-minute buckets -> onset
                              \-> new patterns vs baseline
    repo -> commits + patches -> code-shape detectors -> scored suspects
                              \-> timeline: deploy, change, onset, new pattern
    -> verdict, confidence, remediation, card

and the model becomes an optional narrator that may only cite findings the
engine produced.

Four pieces:

- `app/tools/log_signatures.py` collapses each line to a template (timestamps,
  ids, addresses and numbers become placeholders), keeps the **tail** of a large
  file, buckets by minute, finds the first error minute, and reports the patterns
  that appear only after it.
- `app/tools/diff_signals.py` looks for a small set of code shapes in an added
  diff: an I/O call inside a loop, a removed timeout, an unbounded retry, a
  changed pool/worker limit, a changed config file, a debug flag. It reports the
  file and line so a human can check it in seconds.
- `app/services/correlation.py` builds the timeline and scores each change:
  timing against onset (0.45), overlap with names the failing log uses (0.20),
  code-shape signals (up to 0.35), and agreement with a deploy marker (0.10).
  Confidence is the count of checks that actually passed, capped at 0.85 because
  correlation is not causation.
- `app/services/narrator.py` gives the model the numbered findings and rejects a
  narration that cites a finding that does not exist or writes a number that is
  not in the findings.

## What was rejected, and why

- **Retrieval over runbooks and documentation.** It is the first item on the
  project's own "future improvements" list, and it is more surface, not more
  signal: at 03:00 nobody wants a document search, they want the last thing that
  changed.
- **An autonomous multi-step agent loop with tools.** Impressive in a demo, but
  non-deterministic, slow, expensive, and untestable, and it does not address the
  bottleneck, which is noise and timeline, not reasoning.
- **Automatic patch generation or remediation.** The project's safety boundary
  says advisory only, and an LLM writing a production patch at 03:00 is a worse
  failure than a slow human.
- **Slack/PagerDuty/metrics integrations.** Plumbing. They would need credentials
  and a live system, and they add no insight to the correlation itself. The
  design leaves the seam: any source that produces `ChangeCommit` objects plugs
  into `correlate()`.

## What it gives up

- **It cannot name a cause the log and the diff do not show.** If the failure is
  a bad deploy on a different service, a certificate expiry or a cloud provider
  incident, this says so instead of guessing.
- **Onset is the first error minute.** A slow burn that begins as a warning and
  crosses a threshold later will be dated early. The basis is printed on the card
  so the reader can disagree with it.
- **Templates keep route and path values.** Two requests to different routes are
  two patterns, which overstates novelty on a low-volume log. Volume normalises
  it, but a small log looks noisier than it is.
- **The detectors are heuristics.** They are tuned to be quiet rather than
  complete: a dict `.get()` inside a loop is deliberately not flagged as a query.

## How to check the claims

    python -m app.cli --log demo/n_plus_one_regression/incident.log --patterns
    python demo/run_n_plus_one.py
    pytest -q

The demo builds a throwaway repository whose history matches the log and
reproduces the scenario's expected root cause with no model, no token and no
network.
