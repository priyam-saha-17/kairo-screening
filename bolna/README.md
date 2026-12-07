# Kairo's saved Bolna graph

This directory is a sanitized, versioned export of the saved **Kairo — Candidate
Screening** agent. It is separate from any unsaved draft in the Bolna editor.
The accompanying validation report has no errors or warnings at export time.

Source agent: `23ff7661-76bd-4a7c-9da5-e96958a00f3e`.
See `manifest.json` for the export time and checksums.

## Files and format

- **`kairo.graph.json`** is the graph object returned by the official Bolna MCP
  `get_graph_agent` tool. It is suitable as the `graph` argument to
  `update_graph_agent`, with an appropriate target `agent_id`.
- **`kairo.agent.json`** contains agent identity, welcome message, tasks and
  provider configuration from `get_agent`, excluding account-owner metadata.
  It is a settings snapshot, not a claimed one-request agent-creation payload.
- **`validation.json`** records Bolna's saved-graph validation result.
- **`manifest.json`** describes the source, counts and file SHA-256 checksums.

This is **not** a verified copy of the graph editor's native Export download
wrapper. Do not assume uploading the API snapshot into its Import dialog will
work. Use the documented MCP graph argument or map the settings in the editor.

## Conversation stages

| Node | Behaviour |
| --- | --- |
| `intro` | Identify as an AI screening assistant and ask whether the candidate can proceed |
| `background` | Ask about recent work and relevant experience |
| `skills` | Ask for a concrete example of a core job responsibility |
| `skills_depth` | Ask about a different technical requirement and personal contribution |
| `skills_collaboration` | Cover a third requirement, including collaboration if relevant |
| `logistics` | Start date, notice status/duration, last working date, timing commitments, early release/buyout |
| `location_check` | Confirm current city when the role requires a work city |
| `relocation` | Ask explicitly about relocating when the candidate lives elsewhere |
| `compensation_expectations` | Target amount/range, currency, pay period and compensation basis |
| `compensation_flexibility` | Fixed question asking whether the expectation is firm or discussable |
| `compensation_factors` | Conditional follow-up about factors affecting flexibility |
| `questions` | Candidate questions; unknowns go to recruiter follow-up |
| `close` | Fixed thank-you message and close |

There are **13 nodes and 27 transitions**. Stop/decline routes avoid forcing the
candidate through the remaining stages. An explicitly remote role skips the
city/relocation branch. The graph never asks for current or past pay.

## Runtime variables

The application's `/call` payload sends these values in `user_data`:

| Variable | Value supplied by Kairo |
| --- | --- |
| `candidate_name` | Confirmed candidate name |
| `resume_text` | Parsed résumé text |
| `job_title` | Role title |
| `job_description` | Job description plus recruiter-approved screening preferences |

The response model is `gpt-4o-mini`; routing uses `gpt-4.1-mini`. The exported
tasks include Deepgram Nova-3, ElevenLabs synthesis and Vobiz input/output.
Maximum call duration is 600 seconds, with a 30-second silence hang-up threshold.
The closing and fallback hang-up message are:

> Thank you for your time today. The recruiter will review your responses. Goodbye.

## Restore into a Bolna account

1. Create a separate graph agent in the target Bolna account and note its ID.
2. Connect the [official Bolna MCP server](https://www.bolna.ai/mcp) using a key
   belonging to that account.
3. Supply the complete contents of `kairo.graph.json` as the `graph` argument to
   **`update_graph_agent`**, with the new ID as `agent_id`. This replaces that
   target's graph; do not point it at an unrelated live agent.
4. Reapply the welcome message, voice, transcription, input/output and task
   settings from `kairo.agent.json`. In particular, preserve the static closing,
   `call_hangup_message`, `call_terminate=600`, `hangup_after_silence=30`, and
   `interruptible_hangup_message=false`. The graph update alone does not restore
   all speech and task settings.
5. Configure the target account's provider access and outbound number in Bolna.
   Credentials, owned phone numbers and account entitlements are not transferred
   by these files. A referenced voice must be available to the target account.
6. Run Bolna's **`validate_graph_agent`** against the new ID, inspect the graph,
   and test with a consenting participant.
7. Set `KAIRO_AGENT_ID` in `kairo-screening/intake.py` to the new agent ID before
   running this application against the restored agent.

## Refresh and verify

From the repository root, with `BOLNA_API_KEY` in the environment or ignored `.env`:

```bash
python tools/export_bolna.py --agent-id 23ff7661-76bd-4a7c-9da5-e96958a00f3e
python tools/validate_bolna_export.py
```

The exporter performs read-only MCP calls. It rejects invalid saved graphs and
removes populated credential fields, phone allowlists and runtime context. It
does not export executions, recordings, résumés or account-owner metadata.
Inspect the diff before committing any refreshed snapshot.

The offline validator checks file hashes, unique IDs, transition targets,
reachability from `intro`, counts, and agreement between the graph and agent
snapshots. It does not place a call or contact Bolna.
