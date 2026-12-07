"""Local intake for the Kairo Bolna interviewer."""

import hashlib
import io
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from pypdf import PdfReader

from kairo import interview_job_description, rank_resumes, unique_by_id

TERMINAL = {
    "completed", "failed", "error", "busy", "no-answer", "voicemail",
    "canceled", "cancelled", "stopped", "rejected", "timeout", "balance-low",
}
KAIRO_AGENT_ID = "23ff7661-76bd-4a7c-9da5-e96958a00f3e"


class BolnaError(RuntimeError):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(f"Bolna returned HTTP {status}. {detail}")


def read_resume(path):
    if path.stat().st_size > 15 * 1024 * 1024:
        raise ValueError(f"{path.name}: PDF exceeds 15 MB.")
    return parse_resume(path.read_bytes(), path.name)


def parse_resume(content, filename):
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted or len(reader.pages) > 30:
        raise ValueError(f"{filename}: use an unlocked PDF with at most 30 pages.")
    text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    if not text:
        raise ValueError(f"{filename}: no selectable text. Run OCR on the PDF and try again.")
    return text


def suggest_contact(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    name = next((line for line in lines[:6] if 2 <= len(line.split()) <= 5
                 and all(part.isalpha() for part in line.split())
                 and not re.search(r"\b(resume|curriculum|vitae|profile|engineer|developer|manager)\b",
                                   line, re.I)), "")
    matches = {
        re.sub(r"[^+0-9]", "", number)
        for number in re.findall(r"\+\d[\d ().-]{6,24}\d", text)
    }
    phones = sorted(number for number in matches if re.fullmatch(r"\+[1-9]\d{7,14}", number))
    return name, phones[0] if len(phones) == 1 else ""


def bolna(path, key, payload=None):
    request = Request(
        "https://api.bolna.ai" + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        detail = ""
        try:
            body = json.loads(error.read(8192))
            if isinstance(body, dict):
                detail = body.get("detail") or body.get("message") or body.get("error")
                if isinstance(detail, list):
                    # Validation errors can include the submitted input. Keep only the location and message.
                    detail = " ".join(
                        f"{'.'.join(map(str, item.get('loc', ())))}: {item['msg']}"
                        for item in detail if isinstance(item, dict) and isinstance(item.get("msg"), str)
                    )
        except (ValueError, OSError):
            pass
        if isinstance(detail, str) and detail:
            values = [key]
            if payload is not None:
                values.extend(payload.get("user_data", {}).values())
                values.append(payload.get("recipient_phone_number"))
            for value in sorted((v for v in values if isinstance(v, str) and v), key=len, reverse=True):
                detail = re.sub(re.escape(value), "[redacted]", detail, flags=re.IGNORECASE)
            detail = re.sub(r"\bbn-[\w-]+|\+\d[\d ().-]{6,20}\d", "[redacted]", detail)
            detail = " ".join(detail.split())[:300]
        else:
            detail = ""
        raise BolnaError(error.code, detail or "Check the request and Call History in Bolna.") from None


@contextmanager
def call_ledger():
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url:
        import psycopg

        try:
            with psycopg.connect(database_url, connect_timeout=10) as db:
                def execute(sql, parameters=()):
                    return db.execute(sql.replace("?", "%s"), parameters)

                yield execute, db.commit
        except psycopg.Error as error:
            raise RuntimeError("Could not access the call database. Check its connection before retrying.") from error
    else:
        data_dir = Path.home() / "Library" / "Application Support" / "Kairo"
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(data_dir / "calls.sqlite3")) as db:
            yield db.execute, db.commit


def run_queue(config, ranked, notify, *, request=bolna, poll_interval=5, timeout=900):
    key = os.environ.get("BOLNA_API_KEY", "").strip()
    if not key:
        raise ValueError("Set BOLNA_API_KEY in the environment before starting calls.")
    candidates = unique_by_id(config["candidates"])
    run_key = hashlib.sha256(
        (KAIRO_AGENT_ID + "\n" + config["job_title"] + "\n" + config["job_description"]).encode()
    ).hexdigest()
    with call_ledger() as (execute, commit):
        execute("""CREATE TABLE IF NOT EXISTS calls (
            run TEXT, phone TEXT, execution TEXT, status TEXT,
            PRIMARY KEY (run, phone)
        )""")
        for row in ranked:
            candidate = candidates[row["reference_id"]]
            number = candidate["mobile_number"]
            phone_key = hashlib.sha256(number.encode()).hexdigest()
            claimed = execute(
                """INSERT INTO calls (run, phone, execution, status)
                   VALUES (?, ?, NULL, 'submitting') ON CONFLICT (run, phone) DO NOTHING""",
                (run_key, phone_key),
            ).rowcount
            commit()
            if claimed:
                notify(row["reference_id"], "Requesting call")
                payload = {
                    "agent_id": KAIRO_AGENT_ID,
                    "recipient_phone_number": number,
                    "user_data": {
                        "candidate_name": candidate["candidate_name"],
                        "resume_text": candidate["resume_text"],
                        "job_title": config["job_title"],
                        "job_description": interview_job_description(config),
                    },
                }
                try:
                    result = request("/call", key, payload)
                except BolnaError as error:
                    if error.status in {400, 401, 402, 403, 404, 422, 429}:
                        execute(
                            "DELETE FROM calls WHERE run = ? AND phone = ? AND execution IS NULL",
                            (run_key, phone_key),
                        )
                        commit()
                        notify(row["reference_id"], "Rejected by Bolna")
                    raise
                execution = result.get("execution_id")
                if not isinstance(execution, str) or not execution:
                    raise RuntimeError("Bolna did not return an execution ID. Check Call History before continuing.")
                execute("UPDATE calls SET execution = ?, status = 'queued' WHERE run = ? AND phone = ?",
                        (execution, run_key, phone_key))
                commit()
            execution, status = execute(
                "SELECT execution, status FROM calls WHERE run = ? AND phone = ?",
                (run_key, phone_key),
            ).fetchone()
            commit()
            if not execution:
                raise RuntimeError("A previous request has no execution ID. Check Bolna Call History before continuing.")
            notify(row["reference_id"], f"{status} · {execution}")
            deadline = time.monotonic() + timeout
            while status not in TERMINAL:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Call {execution} is still pending. Start again to resume status checks.")
                details = request("/executions/" + quote(execution, safe=""), key)
                status = str(details.get("status", "")).lower().replace("_", "-")
                notify(row["reference_id"], f"{status} · {execution}")
                if status in TERMINAL:
                    execute("UPDATE calls SET status = ? WHERE run = ? AND phone = ?",
                            (status, run_key, phone_key))
                    commit()
                else:
                    time.sleep(poll_interval)
            notify(row["reference_id"], f"{status} · {execution}")
