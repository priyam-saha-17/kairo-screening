"""Length-normalized BM25 retrieval and explicit criterion coverage."""

import math
import re
from collections import Counter

from kairo import rank_resumes

STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or our the their this to "
    "we will with you your candidate job role company experience required preferred".split()
)


def tokens(text):
    return [word for word in re.findall(r"[\w]+(?:[.+#-][\w+#]+)*", text.casefold())
            if word not in STOP_WORDS]


def lexical_scores(config):
    ranked = rank_resumes(config)
    documents = {row["reference_id"]: Counter(tokens(row["resume_text"]))
                 for row in config["candidates"]}
    query = set(tokens(config["job_description"] + " " + " ".join(
        term for criterion in config["criteria"] for term in criterion["terms"]
    )))
    if not documents:
        return {}
    average = sum(sum(counts.values()) for counts in documents.values()) / len(documents) or 1
    frequencies = Counter(term for counts in documents.values() for term in counts if term in query)
    weights = {term: math.log(1 + (len(documents) - count + .5) / (count + .5))
               for term, count in frequencies.items()}
    denominator = sum(weights.values()) * 2.2
    result = {}
    for row in ranked:
        counts = documents[row["reference_id"]]
        length = sum(counts.values())
        raw = sum(weight * counts[term] * 2.2 /
                  (counts[term] + 1.2 * (.25 + .75 * length / average))
                  for term, weight in weights.items() if counts[term])
        result[row["reference_id"]] = {
            "criterion_coverage": row["resume_score"],
            "bm25_score": raw / denominator if denominator else 0,
        }
    return result
