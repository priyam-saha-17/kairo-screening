# Kairo batch screening

Use one configuration per role. Supply a job description, a list of candidates with
résumé text, and the specific job criteria to check. Use job-relevant résumé text,
with unrelated personal information removed. The demo inputs are fictional.

From this directory, run:

```sh
python3 kairo.py demo.json --out /tmp/kairo-demo
python3 kairo.py demo.json --reviews demo-reviews.json --top 2
```

The first command prints a résumé ranking and exports the Bolna CSV in that order.
The résumé score is the fraction of criteria with at least one exact term match.
Review the term matches and include synonyms for the role. A missing keyword may
still have supporting evidence. Export order does not guarantee the same order
of calls in a concurrent campaign. The demo phone numbers are placeholders.

For a real run, the recruiter can review the batch before uploading it to a
campaign using the Kairo Screening Workflow. Publish the workflow draft first.
Use the candidate reference ID to link completed interviews back to the batch.
Review the call transcript against the same rubric and record each criterion as
0 (no supporting evidence), 1 (partial evidence), or 2 (clear evidence). Keep
incomplete calls pending. Salary expectations and notice period remain discussion
points and have no effect on these scores.

The second command combines résumé score (35%) and reviewed interview score (65%).
It includes ties at the cutoff and marks the list provisional while anyone is
pending. The shortlist is a proposal for recruiter review. Interview judgments
are entered in the reviews JSON. The companion does not dial or fetch calls.

## PDF intake and ordered calling

Run `python3 web_app.py` and open `http://127.0.0.1:8765/`. The browser
workspace keeps the round in the current tab. **Try sample workflow** opens
the fictional sample shortlist without API calls. For local use, copy the
repository's `.env.example` to `.env` and enter your keys there. The file is
ignored by Git. Environment variables take precedence over the local file.

`BOLNA_API_KEY` enables live calls. With `GEMINI_API_KEY`, the browser workflow
uses Gemini 3.5 Flash with medium thinking to score each job criterion from 0 to
2 based on résumé evidence. Hybrid résumé scoring combines 70% Gemini evidence,
20% explicit criterion coverage, and 10% length-normalized BM25 relevance.
These are initial product weights, requiring validation against recruiter-labeled
examples before production use. The score is a ranking signal, not a probability.
The UI exposes component scores and quotes in **Match evidence**. Quotes must
match the supplied résumé text. Cached model results include the rubric and prompt.
Kairo strips the detected candidate name, phone and
email where possible before sending résumé text, along with the job description
and criteria, to Google. Use fictional or properly de-identified résumés with
the free Gemini API tier. Without a Gemini key, ranking uses the screening terms.

Set **Interviews to run** and **Shortlist size** in Role setup. After every
completed call, the server automatically retrieves the Bolna transcript and uses
Gemini 3.5 Flash with medium thinking to assess candidate answers against the
same 0–2 job rubric. Quotes are checked against candidate utterances; interviewer
claims and résumé text cannot substitute for interview evidence. A short delay
while Bolna produces the transcript is retried. Scoring progress and API errors
are visible in Shortlist, with **Retry AI scoring** for failures.

The recommended top N updates automatically using 65% interview score and 35%
résumé match. Incomplete or insufficient interviews are excluded, with an
explanation for review. Salary, notice period and location do not affect skill
scores. **Adjust scores** opens the transcript and prefilled rubric. Recruiters
can change ratings/evidence, mark a call incomplete, or override the résumé
percentage. Saving immediately recalculates the recommendation. Manual edits
always take precedence over subsequent AI refreshes; AI originals are retained
in the current round. These are editable recommendations for recruiter review,
not automatic hiring decisions. Round state still lives in the current tab and
server memory; do not refresh or restart during a screening round.

Bolna's saved agent has a fixed thank-you closing and a fallback hang-up message,
a 600-second maximum duration, and a 30-second silence threshold. Caller hang-ups
and telephony failures can end a call before a farewell is heard. Inspect the
termination reason in **Interview Q&A** and mark unfinished interviews incomplete.
Run regression checks with `python3 -m unittest discover -s tests -v`.

### Render Free

Push the source to a GitHub repository, then in Render choose **New → Blueprint**
and connect that repository. The root `render.yaml` sets up a Free web service.
The Blueprint sets `KAIRO_PUBLIC_ACCESS=true`, so the Render URL opens without
a login. Anyone with that URL can use the app and its configured call/scoring
services. To restore private access, set `KAIRO_PUBLIC_ACCESS=false`; sign in
with username `kairo` and the generated `KAIRO_PASSWORD` in Environment.

For live calls, create a Neon Free Postgres project. Add its TLS connection
string as `DATABASE_URL` and your Bolna key as `BOLNA_API_KEY` in Render's
Environment settings. Add `GEMINI_API_KEY` there to enable Gemini matching.
The cloud call ledger starts empty. Render Free can sleep or restart. After a
restart, start the same queue again to look up existing execution IDs in the
ledger and resume polling.

### Legacy desktop app

Run `python3 -m pip install -r requirements.txt`, then `python3 desktop.py`
from this directory with a Python installation that includes Tk.
Enter the job description and how many candidates to interview, then upload the
résumé PDFs together. The upload screen shows the number of imported résumés. Review the
suggested names and international phone numbers and fill in missing details.
You can also enter a target start window in calendar days from the screening
call, a preferred maximum remaining notice period, and the hiring team's
position on funding a notice buyout. Enter zero for same-day availability.
Kairo asks for the earliest realistic start and follows up on resignation,
last working day, service commitments, and early release when applicable.
Keep tentative dates and buyout requests for recruiter follow-up.
Click **Rank all résumés** to see the full ranking and which candidates made the
interview cutoff. The interview count must be between one and the number imported.
Scanned PDFs need OCR before import. Name and phone suggestions are editable.

Set `BOLNA_API_KEY` in the environment to enable outbound interviews. The app
uses the saved Kairo graph directly. **Start calls in rank order** takes the top
candidates up to the cutoff and waits for each call to finish before dialing
the next. **Export interview queue CSV** exports the same candidates.
The local call log prevents automatic re-dialing for the same role description
and phone. If a submission has no execution ID, check Bolna Call History before
recovering the local queue. CSV export remains available for the Bolna workflow.
