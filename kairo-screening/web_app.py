"""Browser dashboard for the Kairo screening workflow."""

import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import OrderedDict
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import quote, urlsplit

from pypdf.errors import PyPdfError

from intake import bolna, parse_resume, run_queue, suggest_contact
from interview_score import assess_interview
from kairo import compensation_context, rank_resumes, shortlist
from resume_match import MODEL, rank_with_gemini
from settings import load_local_keys

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/heading.ttf": ("heading.ttf", "font/ttf"),
    "/body.ttf": ("body.ttf", "font/ttf"),
}
RUNS = {}
RANKINGS = OrderedDict()
LOCK = Lock()
SCORERS = ThreadPoolExecutor(max_workers=3)


def calling_available():
    key = os.environ.get("BOLNA_API_KEY", "").strip()
    return bool(key and (not os.environ.get("RENDER") or os.environ.get("DATABASE_URL", "").strip()))


def score_interviews(config, ranked, reviews):
    scored = shortlist(config, reviews, len(ranked), ranked=ranked)["shortlist_for_review"]
    return sorted(scored, key=lambda row: (-row["combined_score"], -row["interview_score"],
                                          row["reference_id"]))


def assess_call(run, config, candidate_id, execution):
    try:
        candidate = next(row for row in config["candidates"] if row["reference_id"] == candidate_id)
        # Bolna can mark the phone call completed before its transcript is ready.
        for attempt in range(3):
            details = bolna("/executions/" + quote(execution, safe=""), os.environ["BOLNA_API_KEY"])
            if details.get("transcript"):
                break
            if attempt < 2:
                time.sleep(3)
        review = assess_interview(config, candidate, details, os.environ.get("GEMINI_API_KEY", "").strip())
        review["execution_id"] = execution
        with LOCK:
            run["reviews"][candidate_id] = review
            run["assessments"][candidate_id] = {"status": "done"}
    except Exception as error:
        # Do not expose response payloads, keys or candidate data in unexpected errors.
        detail = str(error) if isinstance(error, (RuntimeError, ValueError)) else "Could not load the call transcript. Retry AI scoring."
        with LOCK:
            run["assessments"][candidate_id] = {"status": "error", "error": detail}


def queue_assessment(run, config, candidate, execution, *, retry=False):
    with LOCK:
        previous = run.setdefault("assessments", {}).get(candidate, {})
        if previous.get("status") in {"scoring", "done"} or (previous and not retry):
            return
        run.setdefault("reviews", {})
        run["assessments"][candidate] = {"status": "scoring"}
    SCORERS.submit(assess_call, run, config, candidate, execution)


def update_run(run, candidate, status, config):
    with LOCK:
        run["statuses"][candidate] = status
    outcome, _, execution = status.partition(" · ")
    if outcome == "completed" and execution:
        queue_assessment(run, config, candidate, execution)


def work(run, config, ranked):
    try:
        run_queue(config, ranked, lambda candidate, status: update_run(run, candidate, status, config))
    except (RuntimeError, ValueError, OSError) as error:
        with LOCK:
            run["error"] = str(error)
    finally:
        with LOCK:
            run["finished"] = True


class Dashboard(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, value, content_type="application/json", extra_headers=()):
        data = json.dumps(value, ensure_ascii=False).encode() if isinstance(value, (dict, list)) else value
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        origin = self.server.public_origin
        if self.headers.get("Host") != urlsplit(origin).netloc or self.headers.get("Origin") not in (None, origin):
            self.reply(403, {"error": "Open the dashboard at its Kairo address."})
            return False
        if self.server.auth_header:
            actual = self.headers.get("Authorization", "").encode("utf-8")
            if not secrets.compare_digest(actual, self.server.auth_header):
                self.reply(401, {"error": "Enter the Kairo username and password."},
                           extra_headers=(("WWW-Authenticate", 'Basic realm="Kairo", charset="UTF-8"'),))
                return False
        return True

    def do_GET(self):
        if self.path == "/healthz":
            self.reply(200, {"ok": True})
            return
        if not self.authorized():
            return
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            self.reply(200, (ROOT / "web" / name).read_bytes(), mime)
        elif self.path == "/api/config":
            self.reply(200, {"connected": calling_available(),
                             "match_model": MODEL if os.environ.get("GEMINI_API_KEY", "").strip() else None})
        else:
            self.reply(404, {"error": "Page unavailable."})

    def do_POST(self):
        if not self.authorized():
            return
        if self.headers.get("X-Kairo-Request") != "1":
            self.reply(403, {"error": "Open the request from the Kairo dashboard."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = 15 * 1024 * 1024 if self.path == "/api/pdf" else 64 * 1024 * 1024
            if not 0 < length <= limit:
                raise ValueError("Request is empty or too large. PDFs are limited to 15 MB each.")
            raw = self.rfile.read(length)
            if self.path == "/api/pdf":
                content = parse_resume(raw, "PDF")
                name, phone = suggest_contact(content)
                result = {"candidate_name": name, "mobile_number": phone, "resume_text": content}
            else:
                result = self.action(json.loads(raw))
            self.reply(200, result)
        except (PyPdfError, ValueError, KeyError, TypeError, RuntimeError) as error:
            self.reply(400, {"error": str(error) or "Could not read this request."})
        except OSError:
            self.reply(502, {"error": "Could not reach Bolna or read the local call log. Try again."})

    def action(self, data):
        if self.path == "/api/demo":
            config = json.loads((ROOT / "demo.json").read_text())
            reviews = json.loads((ROOT / "demo-reviews.json").read_text())
            return {"config": config, "reviews": reviews, "ranked": rank_resumes(config)}
        if self.path in ("/api/status", "/api/evidence"):
            with LOCK:
                run = RUNS.get(data["id"])
                if run is None:
                    raise ValueError("Call session expired. Rank the candidates and resume the queue.")
                if self.path == "/api/status":
                    return {**run, "statuses": dict(run["statuses"]),
                            "reviews": dict(run.get("reviews", {})),
                            "assessments": dict(run.get("assessments", {}))}
                status = run["statuses"].get(data["candidate"], "")
            outcome, _, execution = status.partition(" · ")
            if not execution or outcome != "completed":
                raise ValueError("A completed call is needed to load its transcript.")
            details = bolna("/executions/" + quote(execution, safe=""), os.environ["BOLNA_API_KEY"])
            return {"transcript": details.get("transcript") or "",
                    "duration": details.get("conversation_duration"),
                    "termination": details.get("termination_reason")}
        config = data["config"]
        count = config["interview_count"]
        limit = config["shortlist_count"]
        if (type(count) is not int or type(limit) is not int
                or not 1 <= limit <= count <= len(config["candidates"]) <= 100):
            raise ValueError("Shortlist size must be at most the interview count. Import enough résumés for the planned calls.")
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).digest()
        if self.path == "/api/rank":
            compensation_context(config.get("screening_requirements") or {})
            key = os.environ.get("GEMINI_API_KEY", "").strip()
            use_gemini = key and not data.get("demo") and not data.get("keyword_matching")
            ranked = rank_with_gemini(config, key) if use_gemini else rank_resumes(config)
            token = secrets.token_urlsafe(24)
            with LOCK:
                RANKINGS[token] = (digest, ranked)
                if len(RANKINGS) > 64:
                    RANKINGS.popitem(last=False)
            return {"ranked": ranked, "ranking_id": token, "model": MODEL if use_gemini else None}
        if self.path == "/api/shortlist" and data.get("demo") is True:
            ranked = rank_resumes(config)
        elif self.path in ("/api/shortlist", "/api/call", "/api/assess"):
            with LOCK:
                token = data.get("ranking_id")
                snapshot = RANKINGS.get(token)
                if snapshot and snapshot[0] == digest:
                    RANKINGS.move_to_end(token)
                else:
                    raise ValueError("This ranking expired or the inputs changed. Rank the résumés again.")
            ranked = snapshot[1]
        else:
            raise ValueError("Unknown action.")
        selected = ranked[:count]
        if self.path == "/api/assess":
            queued = 0
            allowed = {row["reference_id"] for row in selected}
            for candidate_id, run_id in data.get("runs", {}).items():
                if candidate_id not in allowed:
                    raise ValueError("Choose a candidate within the interview cutoff.")
                with LOCK:
                    run = RUNS.get(run_id)
                    if run and run.get("config_digest") != digest.hex():
                        raise ValueError("This call belongs to different screening inputs. Restore the original role and ranking.")
                    status = run["statuses"].get(candidate_id, "") if run else ""
                outcome, _, execution = status.partition(" · ")
                if outcome == "completed" and execution:
                    queue_assessment(run, config, candidate_id, execution, retry=True)
                    queued += 1
            if not queued:
                raise ValueError("No completed calls are available to score. Resume the call queue to recover completed records.")
            return {"queued": queued}
        if self.path == "/api/shortlist":
            scored = score_interviews(config, selected, data["reviews"])
            scores = {
                row["reference_id"]: {
                    "interview_score": row["interview_score"],
                    "combined_score": row["combined_score"],
                }
                for row in scored
            }
            return {"shortlist": scored[:limit], "scores": scores}
        if self.path == "/api/call":
            if not calling_available():
                raise ValueError("Live calls require a Bolna API key and, on Render, a persistent call database.")
            candidates = config["candidates"]
            if "candidate" in data:
                selected = [row for row in selected if row["reference_id"] == data["candidate"]]
                if not selected:
                    raise ValueError("Choose a candidate within the interview cutoff.")
            selected_ids = {row["reference_id"] for row in selected}
            targets = [row for row in candidates if row["reference_id"] in selected_ids]
            phones = [row["mobile_number"] for row in candidates]
            if any(not row["candidate_name"].strip() for row in targets):
                raise ValueError("Enter a name for every candidate.")
            for row in targets:
                phone = row["mobile_number"]
                if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone) or phones.count(phone) != 1:
                    raise ValueError(f"{row['candidate_name']}: enter a unique phone number with country code.")
            run_id = secrets.token_urlsafe(24)
            with LOCK:
                if any(not run["finished"] for run in RUNS.values()):
                    raise ValueError("A queue is already running. Wait for it to finish before starting another.")
                run = {"statuses": {}, "finished": False, "error": None, "reviews": {}, "assessments": {},
                       "config_digest": digest.hex()}
                RUNS[run_id] = run
            Thread(target=work, args=(run, config, selected), daemon=True).start()
            return {"id": run_id}
        raise ValueError("Unknown action.")


def make_server(port):
    hosted = bool(os.environ.get("RENDER"))
    public_access = os.environ.get("KAIRO_PUBLIC_ACCESS", "").strip().lower() == "true"
    origin = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/") if hosted else ""
    password = os.environ.get("KAIRO_PASSWORD", "") if hosted else ""
    if hosted and not origin.startswith("https://"):
        raise ValueError("Render requires an HTTPS service URL.")
    if hosted and not public_access and not password.strip():
        raise ValueError("Private hosting requires KAIRO_PASSWORD.")
    server = ThreadingHTTPServer(("0.0.0.0" if hosted else "127.0.0.1", port), Dashboard)
    server.public_origin = origin or f"http://127.0.0.1:{server.server_port}"
    server.auth_header = (b"Basic " + base64.b64encode(f"kairo:{password}".encode())
                          if hosted and not public_access else b"")
    return server


if __name__ == "__main__":
    load_local_keys()
    port = int(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("PORT", "8765"))
    with make_server(port) as server:
        print(f"Kairo is ready at {server.public_origin}", flush=True)
        server.serve_forever()
