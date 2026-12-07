# Kairo technical guide

### Rank résumés. Screen by voice. Review the evidence.

Kairo turns a job description and a pool of PDF résumés into a ranked screening
queue. It calls the selected candidates through Bolna, scores their answers
against the job criteria, and produces an editable shortlist that combines
interview performance with résumé strength.

**[Live app](https://kairo-screening.onrender.com/)** ·
**[Bolna workflow export](../bolna/)** ·
**[Deployment guide](../DEPLOY.md)**

> The current deployment opens without a login. Anyone with the URL can use its
> configured calling and AI services. API keys stay on the server. Public access
> was explicitly enabled for this deployment; see [access control](#access-control).

![Kairo shortlist showing fictional sample candidates](images/kairo-shortlist.png)

## What it does

1. **Define the round.** Enter the role, job description and screening criteria;
   choose how many candidates to interview and how many to shortlist.
2. **Import the candidate pool.** Upload selectable-text PDFs, review extracted
   names and phone numbers, and correct contact details before calling.
3. **Rank every résumé.** Combine evidence-based Gemini assessment with explicit
   criterion coverage and BM25 relevance. Inspect supporting résumé quotes.
4. **Call the top K.** Run outbound screenings sequentially, or call an individual
   candidate within the cutoff. The call ledger helps prevent duplicate dialing.
5. **Assess the interview.** Retrieve the Bolna transcript and automatically score
   candidate answers against the same rubric, with checked evidence quotes.
6. **Recommend the top N.** Combine résumé and interview scores. Recruiters can
   adjust ratings, evidence and résumé scores; the shortlist recalculates.

Hiring preferences include the work city, relocation, target onboarding window,
notice period, notice buyout policy and salary budget. The voice agent asks about
expected compensation, currency, pay period, base versus total compensation,
flexibility and relevant conditions. It does **not** ask for current or past pay.

## Architecture

```mermaid
flowchart TD
    UI[Browser workspace] --> PY[Python HTTP server]
    PY --> PDF[PDF parsing]
    PDF --> MATCH[Gemini + coverage + BM25]
    MATCH --> QUEUE[Top K call queue]
    QUEUE --> BOLNA[Bolna graph agent]
    QUEUE <--> DB[(Neon Postgres call ledger)]
    BOLNA --> TRANSCRIPT[Call transcript]
    TRANSCRIPT --> SCORE[Gemini interview assessment]
    SCORE --> RESULT[Combined score and top N]
    RESULT --> REVIEW[Recruiter review and overrides]
```

| Layer | Implementation |
| --- | --- |
| Browser | HTML, CSS and vanilla JavaScript; locally bundled fonts; no frontend build step |
| Backend | Python `ThreadingHTTPServer`, background call worker, bounded assessment worker pool |
| PDF parsing | `pypdf`; selectable text required |
| Résumé relevance | Gemini structured JSON assessment, criterion coverage and BM25 |
| Assessment model | `gemini-3.5-flash`, medium thinking; defined in `resume_match.py` |
| Voice conversation | Bolna graph agent; saved response model `gpt-4o-mini`, routing model `gpt-4.1-mini` |
| Speech and telephony | Deepgram Nova-3, ElevenLabs and Vobiz in the saved agent configuration |
| Persistence | Neon PostgreSQL on Render; SQLite call ledger locally |
| Hosting | Render Free, configured by `render.yaml` |

The Bolna conversation gathers evidence. Kairo's Python backend performs the
assessment and ranking afterward; the voice agent does not decide hiring outcomes.

## Run locally

Use Python 3.12 or newer. From a fresh clone:

```bash
git clone https://github.com/priyam-saha-17/kairo-screening.git
cd kairo-screening
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r kairo-screening/requirements-render.txt
cp .env.example .env
```

Add your keys to the repository-root `.env` file, then start the server:

```bash
python kairo-screening/web_app.py
```

Open **http://127.0.0.1:8765/**. **Try sample workflow** uses fictional candidates
and sample interviews without dialing or making Gemini requests. The demo also
works without API keys. For live calls, use a Bolna agent your account can access;
the configured agent ID is `KAIRO_AGENT_ID` in `kairo-screening/intake.py`.

### Configuration

| Variable | Purpose |
| --- | --- |
| `BOLNA_API_KEY` | Access the saved agent, place calls and retrieve execution records |
| `GEMINI_API_KEY` | Semantic résumé matching and automatic interview scoring |
| `DATABASE_URL` | PostgreSQL connection string; required for live calling on Render |
| `KAIRO_PUBLIC_ACCESS` | Set to `true` to disable hosted Basic authentication; Blueprint currently enables it |
| `KAIRO_PASSWORD` | Hosted password when public access is disabled; username is `kairo` |
| `PORT` | Server port; defaults to `8765`, supplied by Render in production |

The local `.env` loader reads **only** the two API keys. Set other options as
process environment variables or in Render. Existing environment values take
precedence over `.env`. Never commit `.env`, database connection strings or keys.

## How scores work

### Résumé score

```text
Résumé score = 70% Gemini evidence + 20% criterion coverage + 10% BM25 relevance
```

Gemini grades each job criterion on a 0–2 scale: no evidence, partial/adjacent
evidence, or a concrete supporting example. Positive scores require a quote
present in the supplied résumé. The backend validates the complete rubric and
checks quotes before accepting the assessment. Detected names, phone numbers and
email addresses are removed where possible before matching.

Without a Gemini key, or after choosing **Rank by keywords** following a model
error, the fallback score is the fraction of criteria with an explicit term
match. This fallback is separate from the hybrid formula.

### Interview and combined scores

```text
Interview score = sum of 0–2 criterion ratings / maximum possible rubric total
Combined score  = 65% interview score + 35% résumé score
```

Interview scoring uses candidate answers, not interviewer assertions or résumé
claims. Positive evidence quotes must match a candidate utterance. Incomplete or
insufficient interviews stay outside the recommendation, with a reviewable
reason. Salary, location and notice period do not change the skill score.

The browser recommends up to N candidates, sorting by combined score, then
interview score, then reference ID. **Adjust scores** lets a recruiter change
ratings and evidence, override the résumé percentage, or mark an interview
incomplete. Manual edits take precedence over later AI refreshes.

These weights are initial product choices, not validated hiring probabilities.
The output is a recommendation for human review.

## Bolna workflow

The repository includes the **saved** 13-node, 27-transition graph, global and
node prompts, routing rules, speech settings, call limits and validation report.
It excludes account ownership metadata, call records and credentials.

| File | Contents |
| --- | --- |
| [`bolna/kairo.graph.json`](../bolna/kairo.graph.json) | Canonical graph, start node, prompts, transitions and model settings |
| [`bolna/kairo.agent.json`](../bolna/kairo.agent.json) | Sanitized agent settings, tasks, speech/telephony configuration and matching graph |
| [`bolna/validation.json`](../bolna/validation.json) | Bolna's validation result at export time |
| [`bolna/manifest.json`](../bolna/manifest.json) | Source agent, export timestamp, counts and SHA-256 checksums |
| [`bolna/README.md`](../bolna/README.md) | Node map, runtime variables, restore and re-export instructions |

The main path covers consent, background, three job-specific skill questions,
availability, location/relocation, salary expectations, flexibility, candidate
questions and a fixed thank-you closing. Stop requests route to the close node.

To refresh the snapshot from the saved agent:

```bash
python tools/export_bolna.py
python tools/validate_bolna_export.py
```

The exporter is read-only. It does not change the agent, publish a draft, or place
calls. The JSON is an API graph snapshot; restore instructions explain its format
rather than assuming it is the graph editor's native download wrapper.

## What Neon stores today

| Data | Storage |
| --- | --- |
| Call identity, hashed phone key, Bolna execution ID, call status | Neon on Render; local SQLite otherwise |
| Job description, parsed résumé pool, ranking snapshots | Browser/server memory |
| Interview assessments, manual overrides and shortlist state | Browser/server memory |
| Provider call transcripts and recordings | Bolna/provider account; retrieved on demand |
| API keys and database URL | Local ignored `.env` or Render environment secrets |

A server restart can lose the active round and rankings. Re-enter the same role
and candidates, rank again, and resume the queue to recover existing execution
records. The ledger identifies calls by agent, role title/description and hashed
phone number; changing the role text can create a new call identity.

## Deploy

Follow **[DEPLOY.md](../DEPLOY.md)** for Render Free + Neon Free. Render reads the
Blueprint and prompts for secret values; the database needs a pooled TLS URL.

Free hosting can sleep or restart. Its first response after inactivity can be
slow. Bolna telephony and Gemini usage are separate from hosting allowances.

### Access control

The current Blueprint sets `KAIRO_PUBLIC_ACCESS=true`. To require login again,
set it to `false` in the Blueprint and redeploy. Render generates
`KAIRO_PASSWORD`; the hosted username is `kairo`. Host/origin checks and the
dashboard request header remain enforced in either mode.

## Checks

From the repository root:

```bash
python -m unittest discover -s kairo-screening/tests -v
python tools/validate_bolna_export.py
node --check kairo-screening/web/app.js
```

The regression suite covers ranking, evidence checks, incomplete interviews,
automatic scoring, recruiter overrides, scoring failures and duplicate-call
prevention. Tests mock paid APIs. Node.js is needed only for the JavaScript
syntax check, not to serve the app. An optional **Checks** GitHub Actions workflow
can be run manually from the repository's Actions tab; no API secrets are needed.

## Repository map

```text
.
├── README.md                  # Product, setup and architecture
├── DEPLOY.md                  # Render + Neon deployment
├── render.yaml                # Free-plan deployment Blueprint
├── .env.example               # Credential names only
├── .github/workflows/ci.yml    # Optional manual checks
├── bolna/                     # Saved graph, agent settings and validation
├── docs/images/               # Fictional demo screenshot
├── tools/                     # Read-only exporter and offline graph validator
└── kairo-screening/
    ├── web/                   # Browser UI and bundled font licenses
    ├── web_app.py             # HTTP API and call/scoring orchestration
    ├── intake.py              # PDF parsing, Bolna client and durable call ledger
    ├── resume_match.py        # Gemini résumé rubric and hybrid ranking
    ├── lexical_match.py       # Criterion coverage and BM25
    ├── interview_score.py     # Transcript assessment and quote validation
    ├── kairo.py               # Shared ranking, shortlist and CLI utilities
    ├── desktop.py             # Legacy Tk intake interface
    ├── demo*.json             # Fictional fixtures
    └── tests/                 # Offline regression suite
```

## Current limits

- Selectable-text PDFs only; OCR is not included. Intake permits up to 100
  candidates, with at most 30 pages and 15 MB per PDF.
- Screening-round persistence and per-user data isolation are not implemented.
  The running server permits one active call queue at a time.
- The saved graph asks three skill questions. A large rubric may not receive
  enough interview coverage and can be marked incomplete for review.
- A provider's `completed` call status does not guarantee a complete interview.
  Network failures or caller hang-ups can prevent the closing from being heard.
- The browser caps its recommendation at N. The separate CLI shortlist utility
  retains ties at its cutoff; it is not the browser orchestration path.

Bundled DM Sans and Instrument Serif fonts retain their SIL Open Font License
files under `kairo-screening/web/`. No project-wide open-source license is
declared by this repository.
