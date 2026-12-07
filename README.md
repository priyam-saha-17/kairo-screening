# Kairo

AI-powered résumé matching, voice screening, and editable shortlists.

## [Open the deployed app](https://kairo-screening.onrender.com/)

Click **Try sample workflow** to explore it with fictional candidates—no calls
or Gemini requests are made in demo mode.

## How it works

1. Add the job description, screening requirements, interview count, and shortlist size.
2. Upload PDF résumés and confirm candidate names and phone numbers.
3. Rank the résumés and interview the top candidates through Bolna.
4. Review interview answers, adjust scores if needed, and get the recommended shortlist.

**Résumé match:** 70% Gemini evidence + 20% criterion coverage + 10% BM25 relevance.

**Final score:** 65% interview performance + 35% résumé match.

## Screenshots: every step

All screenshots below use fictional sample data. Expand a step to see the full screen.

<details>
<summary><strong>1. Set up the role and hiring requirements</strong></summary>

Choose the interview and shortlist counts, location, notice period, and salary budget.

![Role setup and hiring requirements](docs/images/01-role-setup.jpg)

</details>

<details>
<summary><strong>2. Upload candidate résumés</strong></summary>

Import PDFs and check the extracted names and phone numbers before ranking.

![Candidate résumé uploads and contact details](docs/images/02-candidates.jpg)

</details>

<details>
<summary><strong>3. Rank candidates and run voice screening</strong></summary>

Review résumé matches, call progress, interview scores, and combined scores.

![Ranked candidate screening queue](docs/images/03-voice-screening.jpg)

</details>

<details>
<summary><strong>4. Read interview questions and answers</strong></summary>

Open a candidate's transcript alongside the interview and combined scores.

![Interview questions and candidate answers](docs/images/04-interview-answers.jpg)

</details>

<details>
<summary><strong>5. Review evidence and adjust scores</strong></summary>

Change criterion ratings or the résumé score; Kairo recalculates the recommendation.

![Editable interview ratings and résumé score override](docs/images/05-adjust-scores.jpg)

</details>

<details open>
<summary><strong>6. View the final shortlist</strong></summary>

Compare the top candidates using résumé strength and interview performance.

![Final recommended shortlist and interview evidence](docs/images/06-shortlist.jpg)

</details>

## Run locally

Requires Python 3.12+. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r kairo-screening/requirements-render.txt
cp .env.example .env
```

Add `BOLNA_API_KEY` and `GEMINI_API_KEY` to `.env`, then run:

```bash
python kairo-screening/web_app.py
```

Open **http://127.0.0.1:8765/**. Demo mode also works without keys. To use your
own Bolna agent, follow the [workflow setup instructions](bolna/README.md).

## What's in this repository?

| Folder / file | Contents |
| --- | --- |
| [kairo-screening/](kairo-screening/) | Complete browser UI, Python backend, ranking, calling, assessment, and tests |
| [bolna/](bolna/) | Saved 13-node / 27-transition graph, agent settings, validation, and restore instructions |
| [tools/](tools/) | Read-only Bolna exporter and offline export validator |
| [DEPLOY.md](DEPLOY.md) | Render Free + Neon Free deployment instructions |
| [Technical guide](docs/TECHNICAL.md) | Architecture, configuration, scoring details, storage, and limitations |

The stack is **Python + HTML/CSS/JavaScript + Gemini + Bolna + Neon PostgreSQL**,
hosted on Render. API keys, database credentials, and real candidate/call data
are intentionally excluded from GitHub.

## Checks

```bash
python -m unittest discover -s kairo-screening/tests -v
python tools/validate_bolna_export.py
node --check kairo-screening/web/app.js
```

Neon currently persists the **call ledger**, not the full screening round.
Rankings, assessments, and manual edits can be lost on a server restart.
The deployed app is public; calls and AI requests use the configured provider
accounts and can incur charges. Hosting is on free plans and may sleep when idle.
