import argparse
from datetime import date

from agent.investigate import run_investigation
from core.clients import get_engine


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a deterministic branch investigation")
    parser.add_argument("--branch-id", type=int, required=True)
    parser.add_argument("--period-start", type=date.fromisoformat, required=True)
    parser.add_argument("--period-end", type=date.fromisoformat, required=True)
    parser.add_argument("--aspect")
    parser.add_argument("--anomaly-id", type=int)
    args = parser.parse_args()

    with get_engine().begin() as connection:
        result = run_investigation(
            connection,
            args.branch_id,
            args.period_start,
            args.period_end,
            args.aspect,
            args.anomaly_id,
        )

    print(result["report_md"])


if __name__ == "__main__":
    main()
