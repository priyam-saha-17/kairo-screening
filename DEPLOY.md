# Deploy Kairo on Render Free with Neon Free

The repository includes the Python server, browser UI and a Render Blueprint.
Use a private GitHub repository. The `.env` file and call databases must stay
outside the repository; upload credentials through Render's secret settings.

1. Create a Neon Free Postgres project, choose a nearby region, and copy the
   pooled TLS connection string from **Connect**. Keep this string private.
2. Push this repository to GitHub. In Render select **New → Blueprint**, connect
   that repository and select its branch. Review the plan: **Free**.
3. Enter the three prompted secrets: `BOLNA_API_KEY`, `GEMINI_API_KEY`, and
   `DATABASE_URL` (the Neon connection string, with `sslmode=require`).
4. Create the Blueprint. Render installs `requirements-render.txt`, starts
   `python web_app.py` and checks `/healthz` automatically.
5. Once Live, open the provided HTTPS `onrender.com` URL. With the Blueprint's
   `KAIRO_PUBLIC_ACCESS=true` setting, the app opens directly without a login.
   Anyone with the URL can use the screening and outbound-call controls.
   API keys remain server-side. To restore private access, set
   `KAIRO_PUBLIC_ACCESS=false`; username `kairo` and the generated
   `KAIRO_PASSWORD` under Environment then protect the app.

The Blueprint never stores API key values. If deploying an existing Blueprint,
new `sync: false` secrets must be added to its Environment settings manually.

## Verify the deployment

- `/healthz` returns `{"ok": true}`. This endpoint intentionally has no login.
- Public mode opens the app without credentials; private mode prompts for login.
- **Try sample workflow** displays fictional results without placing calls.
- The sidebar should show **Bolna key loaded**. On Render, both a Bolna key
  and `DATABASE_URL` are required for live calling.
- Test Gemini matching and a call only with a consenting participant. A completed
  interview should show AI scoring followed by an editable recommendation.

## Free-plan constraints

Render sleeps after idle periods. The first visit can take about a minute.
Its filesystem is ephemeral. Neon stores the call ledger to prevent duplicate
calls; the current screening round, rankings and manual score edits still live
in browser/server memory. Keep the tab open through a round. A restart needs
the same role/candidates reranked and the queue resumed to recover saved calls.
This configuration is suitable for a demo or pilot; persistent rounds and
per-user accounts are still needed for a multi-user production service.

Hosting can remain free within plan allowances. Bolna calls and Gemini requests
are billed separately according to those accounts.

References: https://render.com/docs/free,
https://render.com/docs/blueprint-spec,
https://neon.com/docs/connect/connection-pooling.
