"""Evaluate an explicitly supplied, human-labeled real dataset. No generated records."""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from zero_agent.config import Settings
from zero_agent.engine import Planner
from zero_agent.models import Opportunity, RunRequest, utcnow


def main():
    parser = argparse.ArgumentParser(description="실제 입력 JSONL과 사람이 작성한 판단 라벨로 평가")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", type=Path, default=Path("artifacts/evaluation.json"))
    parser.add_argument("--as-of", help="재현 평가 기준 시각 ISO8601; 시간대 필수")
    args = parser.parse_args()
    settings = Settings()
    at = datetime.fromisoformat(args.as_of) if args.as_of else utcnow()
    if at.tzinfo is None:
        parser.error("--as-of에는 +09:00 또는 +00:00 시간대가 필요합니다.")
    rows = [json.loads(line) for line in args.dataset.read_text().splitlines() if line.strip()]
    if not rows:
        parser.error("실제 데이터가 없습니다. 예시 결과를 생성하지 않습니다.")
    results = []
    start = time.perf_counter()
    for row in rows:
        if row.get("data_origin") != "real_user_or_public_source":
            parser.error("각 행에 data_origin=real_user_or_public_source를 명시해야 합니다.")
        opportunity = Opportunity.model_validate(row["opportunity"])
        if not opportunity.evidence:
            parser.error("원문 증빙이 없는 행은 실데이터 평가로 집계할 수 없습니다.")
        expected = row["expected_decision"]
        if expected not in {"ready", "review", "blocked"}:
            parser.error("expected_decision은 ready/review/blocked입니다.")
        result = Planner(settings.usd_krw, clock=lambda: at).run(
            [opportunity], RunRequest.model_validate(row.get("request", {}))
        )
        actual = result.items[0].decision
        results.append({"id": opportunity.id, "expected": expected, "actual": actual, "correct": expected == actual})
    report = {"evaluated_at": utcnow().isoformat(), "as_of": at.isoformat(), "cases": len(results),
              "correct": sum(r["correct"] for r in results),
              "decision_accuracy": sum(r["correct"] for r in results) / len(results),
              "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
              "scope": "deterministic planning only; not payout/LLM quality validation",
              "source_authenticity": "declared by dataset author, not independently verified",
              "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(results)}개 실제 입력의 계획 판단을 평가했습니다: {args.output}")


if __name__ == "__main__":
    main()
