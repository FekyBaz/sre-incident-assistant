# 🚀 SRE Incident Assistant

> 🏆 This repository is my official submission for the [**Tips Hindawi**](https://www.tipshindawi.com/) **Challenge (June–July) 2026**.

An AI-powered incident investigation assistant that combines LLM reasoning with structured evidence from application logs and Git repositories to accelerate Root Cause Analysis (RCA).

---

## 👤 Participant

| Field | Value |
| --- | --- |
| Full Name | Mohamed Elfeky |
| Project Name | SRE Incident Assistant |
| GitHub Username | [FekyBaz](https://github.com/FekyBaz) |
| Challenge Batch | June–July 2026 |
| Training Program | Large Language Models (LLMs) Program |
| Organization | [**Edrak for Ai**](https://edrak4ai.com/en) |

---

## 📖 Project Overview

When a production incident occurs, engineers often need to correlate information from application logs, recent deployments, Git commits, code changes, and technical documentation.

**SRE Incident Assistant** is designed to reduce this investigation effort by collecting relevant technical evidence and using an LLM to analyze it.

The system follows this workflow:

```text
Incident
   ↓
Evidence Collection
   ↓
Log Analysis + Git Analysis
   ↓
Hypothesis Generation
   ↓
Evidence Verification
   ↓
Root Cause Analysis
   ↓
Suggested Fix
   ↓
Incident Report
```

The assistant is designed as an investigation aid rather than an autonomous production operator. AI-generated conclusions should be verified by a human before changes are applied.

---

## 🕒 The 03:00 mode: correlation with no model in the loop

An incident assistant that needs an API key, a quota and a working provider is
not much use at the moment it matters. The tool now runs a **deterministic**
investigation first, and treats the model as an optional narrator on top of it.

```bash
python -m app.cli --log /var/log/api.log --git-path /srv/app
```

No API key, no GitHub token, no network. It answers four questions:

1. **When did it start?** The first error minute, with the quiet baseline it was
   measured against.
2. **What changed just before that?** Recent commits scored on timing, on files
   the failing log names, and on the shape of the code they add.
3. **What is new?** Log lines are collapsed into patterns; patterns that appear
   only after onset are reported, the rest are counted and dropped.
4. **What do I do in the next five minutes?** A remediation matched to the code
   shape that was actually found, not a generic checklist.

```text
INCIDENT CARD  |  HIGH  |  API latency regression after deployment
==============================================================================
VERDICT
  Onset at 2026-10-04 10:05:00Z (first error minute). The change most
  consistent with the evidence is ea105e0 "orders: load items per order",
  committed 6 min before onset and touching app.py. In that diff:
  db_call_in_loop at app.py:12 - an I/O call sits inside the loop opened at
  line 11: one round trip per iteration. The pattern that appears with the
  incident is `<ts> WARN database query count elevated route=/orders
  queries=<n>` (1 occurrence, first at 2026-10-04 10:05:47Z).

CONFIDENCE  85%  |  deterministic, no model used  |  12 evidence items

ONSET  2026-10-04 10:05Z
CHANGE BEFORE ONSET
  ea105e0  orders: load items per order  (6 min before onset)
  files: app.py
  * db_call_in_loop at app.py:12 - an I/O call sits inside the loop opened at
    line 11: one round trip per iteration
NOISE
  50,800 lines -> 3 distinct patterns; 2 of them first appear at onset
```

On a 50,800-line log the pattern pass takes about half a second and reduces the
file to three distinct shapes, which is the difference between a responder
reading the card and closing the tab.

Reproduce the whole thing with the bundled scenario, offline:

```bash
python demo/run_n_plus_one.py
```

`--narrate` adds a model explanation, but only over findings the tool computed.
A narration that cites a finding that does not exist, or writes a number that is
not in the findings, is rejected rather than shown.

Design notes, including what this deliberately does not do:
[docs/DETERMINISTIC_CORRELATION.md](docs/DETERMINISTIC_CORRELATION.md).

---

## ✨ Features

- 📝 Incident title, description, error message, and severity input
- 🕒 Deterministic correlation: onset detection, change ranking, log pattern reduction, no model required
- 📄 Application log upload and analysis
- 🔎 Extraction of relevant errors, warnings, and timestamps
- 🐙 GitHub repository integration
- 📌 Recent commit retrieval
- 🔬 Commit and code-diff analysis
- 🧠 LLM-powered incident investigation
- 💡 Candidate hypothesis generation
- 🔗 Evidence-backed root cause analysis
- 📊 Confidence scoring
- 🛠️ Recommended remediation
- 📋 Structured incident report generation
- ⚠️ Explicit handling of insufficient evidence

---

## 🛠️ Technologies Used

### Core

- Python
- FastAPI
- Streamlit
- Pydantic

### AI

- Large Language Model API
- Structured LLM outputs
- Tool-based investigation workflow

### Integrations

- GitHub API

### Data Processing

- Python standard library
- Pandas where useful
- Log parsing and structured evidence extraction

The LLM provider is kept replaceable so the system can support different providers without changing the core investigation workflow.

---

## ⚙️ Installation

```bash
git clone https://github.com/FekyBaz/sre-incident-assistant.git
cd sre-incident-assistant

python -m venv .venv

# Windows
.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate

pip install -e ".[dev]"
```

Nothing is required for the deterministic path: `python -m app.cli --log <file> --git-path <checkout>`
runs with no API key, no GitHub token and no network. Create a `.env` from `.env.example` only for the
parts that call out: `LLM_API_KEY` for `--narrate` or the LLM investigation endpoint, `GITHUB_TOKEN`
for the GitHub evidence tools.

---

## 🚀 Usage

The intended MVP workflow is:

1. Enter an incident description.
2. Upload the relevant application logs.
3. Provide the GitHub repository URL.
4. Start the investigation.
5. Review extracted evidence.
6. Review candidate hypotheses.
7. Inspect the identified root cause and confidence.
8. Review the suggested remediation.
9. Generate the final incident report.

Detailed usage instructions and screenshots will be added with the completed MVP.

---

## 🏗️ Architecture

```text
                    ┌─────────────────────┐
                    │        User         │
                    └──────────┬──────────┘
                               ↓
                    ┌─────────────────────┐
                    │      Streamlit      │
                    │         UI          │
                    └──────────┬──────────┘
                               ↓
                    ┌─────────────────────┐
                    │    FastAPI Backend  │
                    └──────────┬──────────┘
                               ↓
                    ┌─────────────────────┐
                    │ Investigation Engine│
                    └──────────┬──────────┘
                               ↓
              ┌────────────────┼────────────────┐
              ↓                ↓                ↓
        ┌────────────┐   ┌────────────┐   ┌────────────┐
        │ Log Tools  │   │ Git Tools  │   │ Docs/RAG   │
        └────────────┘   └────────────┘   └────────────┘
                               ↓
                       ┌───────────────┐
                       │      LLM      │
                       └───────┬───────┘
                               ↓
                       ┌───────────────┐
                       │   Pydantic    │
                       │ Structured    │
                       │    Output     │
                       └───────┬───────┘
                               ↓
                       Incident Report
```

---

## 📸 Demo

The final demonstration will use a small repository containing a deliberately introduced software regression.

Example scenario:

> API latency increases after a deployment because a code change introduces an N+1 database query.

The assistant will analyze the incident, correlate the logs with recent Git changes, identify the likely regression, provide supporting evidence, and suggest a remediation.

Screenshots, GIFs, and the final demo video will be added after the MVP is completed.

---

## 📈 Results

The project will be evaluated using a small benchmark of known incidents.

Planned evaluation criteria include:

- Root cause accuracy
- Evidence relevance
- Hallucination rate
- Tool selection
- Structured output validity

Final quantitative results will be added after the evaluation phase.

---

## 🔮 Future Improvements

- Documentation RAG
- Metrics and observability integrations
- Multiple investigation agents
- Automatic patch generation
- Automated regression-test generation
- Slack and PagerDuty integrations
- Production observability integrations
- Post-mortem knowledge base
- Historical incident learning

These features are outside the initial MVP scope and will only be considered after the core workflow is stable.

---

## 📚 Project Documentation

The detailed project scope and implementation requirements are available in:

- [Project Specification](docs/PROJECT_SPECIFICATION.md)

---

## 📚 About the Challenge

This project was developed as part of the [**Tips Hindawi**](https://www.tipshindawi.com/) **Challenge (June–July) 2026**.

[Tips Hindawi](https://www.tipshindawi.com/) is the internships department of [**Edrak for Ai**](https://edrak4ai.com/en), and the challenge encourages participants to build real-world projects, apply practical skills, and showcase their work through GitHub.

For more information about the challenge, training programs, and upcoming batches, visit the official [Tips Hindawi](https://www.tipshindawi.com/) website.

---

## 📄 License

This project is shared for educational and portfolio purposes.


## Local Development

Install the project and development dependencies:

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Configure environment variables from `.env.example`, then run the API:

```bash
uvicorn app.main:app --reload
```

Open the interactive API docs at `/docs`.

Run the Streamlit demo:

```bash
streamlit run streamlit_app.py
```

The MVP accepts incident context, optional logs, and an optional GitHub repository. The investigation engine collects bounded evidence, asks the LLM for a structured RCA, validates evidence references, and renders a Markdown incident report.

## Evaluation

A five-scenario benchmark is available in `evaluation/benchmark.json`. The evaluation methodology is documented in `evaluation/README.md`.

## Demo Scenario

The repository includes an intentionally regressed N+1 query scenario under `demo/n_plus_one_regression/`.
It demonstrates the intended evidence chain: latency regression → elevated database query count → database timeout/pool wait → recent code change containing a database call inside a loop.

See `demo/n_plus_one_regression/README.md` for the walkthrough and `evaluation/n_plus_one_expected.json` for the expected RCA.

## Safety Boundary

The assistant is advisory. It does not modify production systems, deploy code, execute remediation, or treat an LLM conclusion as established fact without evidence.
