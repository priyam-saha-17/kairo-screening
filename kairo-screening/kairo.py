"""Prepare a Bolna batch and combine explicit résumé matches with reviewed calls."""

import argparse
import csv
import json
import math
import re
from pathlib import Path


def unique_by_id(records):
    indexed = {}
    for record in records:
        key = record["reference_id"]
        if not key or key in indexed:
            raise ValueError(f"Missing or duplicate reference_id: {key!r}")
        indexed[key] = record
    return indexed


def rank_resumes(config):
    criteria = config["criteria"]
    keys = [criterion["id"] for criterion in criteria]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("Supply at least one criterion and use unique criterion IDs.")
    if not config["job_description"].strip():
        raise ValueError("Provide the job description.")
    for criterion in criteria:
        if not criterion["terms"] or any(not term.strip() for term in criterion["terms"]):
            raise ValueError("Each job criterion needs at least one nonempty search term.")
    ranked = []
    for key, candidate in unique_by_id(config["candidates"]).items():
        if not candidate["resume_text"].strip():
            raise ValueError(f"Missing résumé text for {key}.")
        matches = {}
        for criterion in criteria:
            matches[criterion["id"]] = [
                term for term in criterion["terms"]
                if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", candidate["resume_text"], re.I)
            ]
        ranked.append({"reference_id": key, "resume_matches": matches,
                       "resume_score": sum(bool(terms) for terms in matches.values()) / len(keys)})
    return sorted(ranked, key=lambda row: (-row["resume_score"], row["reference_id"]))


def compensation_context(screening):
    band = screening.get("compensation")
    if band is None:
        return ""
    if not isinstance(band, dict):
        raise ValueError("Enter a valid compensation range.")
    minimum, maximum = band.get("minimum"), band.get("maximum")
    currency, period, basis = band.get("currency"), band.get("period"), band.get("basis")
    share = band.get("share_on_request")
    if (type(minimum) is not int or type(maximum) is not int
            or not 1 <= minimum <= maximum <= 10**12
            or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
            or period not in ("year", "month", "hour") or basis not in ("total", "base")
            or type(share) is not bool):
        raise ValueError("Enter a valid compensation minimum, maximum, currency, pay period and basis.")
    basis_name = "total compensation / CTC" if basis == "total" else "base salary / fixed pay"
    if not share:
        return (f"Compensation discussion format: {currency} per {period}, {basis_name}. "
                "If asked for the employer's budget, refer the question to the recruiter.")
    return (f"Approved employer compensation range: {currency} {minimum:,}–{maximum:,} per {period}, "
            f"{basis_name}. The recruiter authorizes sharing this range only if the candidate asks. "
            "Compare only like-for-like expectations.")


def interview_job_description(config):
    description = config["job_description"]
    screening = config.get("screening_requirements")
    if not screening:
        return description
    lines = []
    city = " ".join(screening.get("job_city", "").split())
    if city:
        lines.append(
            f"Job location city: {city}. Unless the role is explicitly remote, ask where the "
            f"candidate is currently based. If they are based outside {city} and the role "
            "requires working there, ask whether they are open to relocating. "
            "Do not infer location from the résumé or ask about birthplace."
        )
    if "onboarding_days" in screening:
        lines.append(f"Target start within {screening['onboarding_days']} calendar days of the screening call.")
    if "notice_days" in screening:
        lines.append(f"Preferred maximum remaining notice: {screening['notice_days']} calendar days.")
    if screening.get("buyout_policy"):
        lines.append(f"Hiring team's notice buyout policy: {screening['buyout_policy']}.")
    compensation = compensation_context(screening)
    if compensation:
        lines.append(compensation)
    return "\n\n".join((description, "Recruiter screening preferences\n" + "\n".join(lines))) if lines else description


def prepare(config, out):
    ranked = rank_resumes(config)
    candidates = unique_by_id(config["candidates"])
    columns = ["reference_id", "mobile_number", "candidate_name", "job_title",
               "job_description", "resume_text"]
    out.mkdir(parents=True, exist_ok=True)
    with (out / "bolna-batch.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for result in ranked:
            candidate = candidates[result["reference_id"]]
            writer.writerow({
                "reference_id": result["reference_id"],
                "mobile_number": candidate["mobile_number"],
                "candidate_name": candidate["candidate_name"],
                "job_title": config["job_title"],
                "job_description": interview_job_description(config),
                "resume_text": candidate["resume_text"],
            })
    return ranked


def shortlist(config, reviews, limit, *, ranked=None):
    if limit < 1:
        raise ValueError("Top N must be at least 1.")
    if ranked is None:
        ranked = rank_resumes(config)
    reviewed = unique_by_id(reviews)
    unknown = set(reviewed) - {row["reference_id"] for row in ranked}
    if unknown:
        raise ValueError(f"Reviews contain unknown candidate IDs: {sorted(unknown)}")
    keys = {criterion["id"] for criterion in config["criteria"]}
    scored, pending = [], []
    for row in ranked:
        key = row["reference_id"]
        review = reviewed.get(key)
        if not review or review.get("status") != "reviewed":
            pending.append(key)
            continue
        ratings = review["ratings"]
        if set(ratings) != keys:
            raise ValueError(f"{key}: provide one reviewed rating per criterion.")
        if any(type(item["score"]) is not int or not 0 <= item["score"] <= 2
               or not item["evidence"].strip() for item in ratings.values()):
            raise ValueError(f"{key}: every rating needs a 0–2 integer score and evidence.")
        interview_score = sum(item["score"] for item in ratings.values()) / (2 * len(keys))
        resume_score = review.get("resume_score_override", row["resume_score"])
        if (type(resume_score) not in (int, float) or not math.isfinite(resume_score)
                or not 0 <= resume_score <= 1):
            raise ValueError(f"{key}: résumé score override must be between 0 and 100 percent.")
        scored.append({**row, "original_resume_score": row["resume_score"], "resume_score": resume_score,
                       "score_source": review.get("source", "human"), "interview_score": interview_score,
                       "combined_score": round(0.35 * resume_score + 0.65 * interview_score, 6),
                       "interview_evidence": ratings})
    scored.sort(key=lambda row: (-row["combined_score"], row["reference_id"]))
    # Retain ties at the cutoff so the reviewer sees the full decision.
    cutoff = scored[min(limit, len(scored)) - 1]["combined_score"] if scored else None
    return {"provisional": bool(pending), "pending_review": pending,
            "requested_count": limit,
            "shortlist_for_review": [row for row in scored if row["combined_score"] >= cutoff]
            if scored else []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configuration", type=Path)
    parser.add_argument("--out", type=Path, default=Path("kairo-output"))
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args()
    try:
        config = json.loads(args.configuration.read_text(encoding="utf-8"))
        if args.reviews:
            result = shortlist(config, json.loads(args.reviews.read_text(encoding="utf-8")), args.top)
        else:
            result = prepare(config, args.out)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"Kairo: {error}\n")


if __name__ == "__main__":
    main()
