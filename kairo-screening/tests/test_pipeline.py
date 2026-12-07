"""Regression checks for ranking, evidence validation and call retries."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from intake import run_queue
from lexical_match import lexical_scores
from resume_match import _cache, rank_with_gemini
from web_app import Dashboard, assess_call, update_run
from interview_score import assess_interview, transcript_turns


def configuration():
    return {
        "job_title": "Backend engineer",
        "job_description": "Build HTTP order APIs and optimize PostgreSQL queries.",
        "criteria": [{"id": "api", "terms": ["HTTP API", "REST API"]}],
        "interview_count": 2, "shortlist_count": 1,
        "candidates": [
            {"reference_id": "a", "candidate_name": "Fixture A", "mobile_number": "+12025550101",
             "resume_text": "Built order endpoints returning JSON over HTTP."},
            {"reference_id": "b", "candidate_name": "Fixture B", "mobile_number": "+12025550102",
             "resume_text": "Skills: REST API."},
        ],
    }


class PipelineTests(unittest.TestCase):
    def setUp(self):
        _cache.clear()

    def test_lexical_score_is_bounded_and_tolerates_empty_tokens(self):
        config = configuration()
        for score in lexical_scores(config).values():
            self.assertTrue(0 <= score["bm25_score"] <= 1)
            self.assertTrue(0 <= score["criterion_coverage"] <= 1)
        config["candidates"][0]["resume_text"] = "and the for"
        self.assertEqual(lexical_scores(config)["a"]["bm25_score"], 0)
        config["candidates"] = []
        self.assertEqual(lexical_scores(config), {})

    def test_hybrid_recognizes_semantic_evidence_and_reports_components(self):
        def evaluate(payload, key):
            text = json.loads(payload)["resume"]
            score = 2 if "endpoints" in text else 1
            return [{"criterion": 1, "score": score,
                     "evidence": text if score == 2 else "REST API"}]
        with patch("resume_match.evaluate", side_effect=evaluate) as api:
            rows = rank_with_gemini(configuration(), "test-key")
            self.assertEqual(rows[0]["reference_id"], "a")
            for row in rows:
                parts = row["match_components"]
                expected = .7 * parts["llm_score"] + .2 * parts["criterion_coverage"] + .1 * parts["bm25_score"]
                self.assertAlmostEqual(row["resume_score"], expected, places=6)
            rank_with_gemini(configuration(), "test-key")
            self.assertEqual(api.call_count, 2)

    def test_invented_quote_does_not_enter_ranking(self):
        with patch("resume_match.evaluate", return_value=[
                {"criterion": 1, "score": 2, "evidence": "Invented experience"}]):
            with self.assertRaisesRegex(RuntimeError, "quote"):
                rank_with_gemini(configuration(), "test-key")

    def test_scores_match_shortlist_and_incomplete_is_excluded(self):
        config = configuration()
        config["candidates"].append({
            "reference_id": "c", "candidate_name": "Fixture C",
            "mobile_number": "+12025550103", "resume_text": "HTTP API",
        })
        config["interview_count"] = 3
        reviews = [
            {"reference_id": "a", "status": "reviewed",
             "ratings": {"api": {"score": 2, "evidence": "Explained own API."}}},
            {"reference_id": "b", "status": "reviewed",
             "ratings": {"api": {"score": 0, "evidence": "No example provided."}}},
            {"reference_id": "c", "status": "incomplete"},
        ]
        handler = object.__new__(Dashboard)
        handler.path = "/api/shortlist"
        result = handler.action({"config": config, "demo": True, "reviews": reviews})
        self.assertEqual(result["shortlist"][0]["reference_id"], "a")
        self.assertEqual(set(result["scores"]), {"a", "b"})
        self.assertEqual(result["scores"]["a"]["combined_score"], .65)

    def test_retry_resumes_execution_without_redialing(self):
        with tempfile.TemporaryDirectory() as root, patch("intake.Path.home", return_value=Path(root)), patch.dict(
                os.environ, {"BOLNA_API_KEY": "test", "DATABASE_URL": ""}):
            request = Mock(side_effect=[{"execution_id": "example"}, {"status": "completed"}])
            statuses = []
            for _ in range(2):
                run_queue(configuration(), [{"reference_id": "a"}],
                          lambda _, status: statuses.append(status), request=request)
            self.assertEqual(request.call_count, 2)
            self.assertIn("queued · example", statuses)
            self.assertEqual(statuses[-1], "completed · example")

    def test_automatic_assessment_uses_only_candidate_quotes(self):
        config = configuration()
        details = {"transcript": "assistant: I built an API.\nuser: I built the order endpoint and wrote its tests."}
        result = {"complete": True, "summary": "Concrete ownership example.", "ratings": [
            {"criterion": 1, "asked": True, "score": 2,
             "quote": "I built the order endpoint", "reason": "Explained personal API delivery."}]}
        with patch("interview_score.evaluate", return_value=result):
            review = assess_interview(config, config["candidates"][0], details, "test-key")
            self.assertEqual(review["status"], "reviewed")
            self.assertEqual(review["source"], "ai")
        result["ratings"][0]["quote"] = "I built an API."
        with patch("interview_score.evaluate", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "candidate answer"):
                assess_interview(config, config["candidates"][0], details, "test-key")

    def test_unasked_criteria_and_rescheduled_interviews_are_incomplete(self):
        config = configuration()
        result = {"complete": True, "summary": "Candidate asked to reschedule.", "ratings": [
            {"criterion": 1, "asked": False, "score": 0, "quote": "", "reason": "Not assessed."}]}
        with patch("interview_score.evaluate", return_value=result):
            review = assess_interview(config, config["candidates"][0],
                                      {"transcript": [{"role": "user", "content": "Can we reschedule?"}]}, "test-key")
        self.assertEqual(review["status"], "incomplete")
        self.assertEqual(transcript_turns([{"role": "human", "text": "answer"}])[0]["role"], "candidate")

    def test_missing_and_invalid_assessments_do_not_create_scores(self):
        config = configuration()
        with patch("interview_score.evaluate") as model:
            with self.assertRaisesRegex(RuntimeError, "transcript"):
                assess_interview(config, config["candidates"][0], {"transcript": ""}, "test-key")
            model.assert_not_called()
        with patch("interview_score.evaluate", return_value={"complete": True, "summary": "x", "ratings": []}):
            with self.assertRaisesRegex(RuntimeError, "every"):
                assess_interview(config, config["candidates"][0], {"transcript": "user: I built an API"}, "test-key")

    def test_completed_callback_schedules_once_and_updates_scores(self):
        config = configuration()
        run = {"statuses": {}, "reviews": {}, "assessments": {}}
        with patch("web_app.SCORERS.submit") as submit:
            update_run(run, "a", "completed · execution-a", config)
            update_run(run, "a", "completed · execution-a", config)
            submit.assert_called_once()
        result = {"reference_id": "a", "status": "reviewed", "source": "ai",
                  "ratings": {"api": {"score": 2, "evidence": "Owned the API."}}}
        with patch("web_app.bolna", return_value={"transcript": "user: Owned the API."}), patch(
                "web_app.assess_interview", return_value=result), patch.dict(os.environ, {"BOLNA_API_KEY": "test"}):
            assess_call(run, config, "a", "execution-a")
        handler = object.__new__(Dashboard)
        handler.path = "/api/shortlist"
        output = handler.action({"config": config, "demo": True, "reviews": list(run["reviews"].values())})
        self.assertEqual(output["shortlist"][0]["reference_id"], "a")
        self.assertEqual(output["scores"]["a"]["combined_score"], .65)
        self.assertEqual(run["assessments"]["a"]["status"], "done")

    def test_recruiter_override_recalculates_and_validates_resume_score(self):
        config = configuration()
        handler = object.__new__(Dashboard)
        handler.path = "/api/shortlist"
        review = {"reference_id": "a", "status": "reviewed", "source": "human", "resume_score_override": .8,
                  "ratings": {"api": {"score": 1, "evidence": "Partial example."}}}
        output = handler.action({"config": config, "demo": True, "reviews": [review]})
        self.assertEqual(output["scores"]["a"]["combined_score"], .605)
        self.assertEqual(output["shortlist"][0]["original_resume_score"], 0)
        review["resume_score_override"] = 1.1
        with self.assertRaisesRegex(ValueError, "override"):
            handler.action({"config": config, "demo": True, "reviews": [review]})

    def test_scoring_failure_is_visible_and_retryable(self):
        run = {"statuses": {}, "reviews": {}, "assessments": {"a": {"status": "scoring"}}}
        with patch("web_app.bolna", side_effect=RuntimeError("Transcript unavailable")), patch.dict(
                os.environ, {"BOLNA_API_KEY": "test"}):
            assess_call(run, configuration(), "a", "execution-a")
        self.assertEqual(run["assessments"]["a"]["status"], "error")
        self.assertFalse(run["reviews"])


if __name__ == "__main__":
    unittest.main()
