"""Explore a proposed idea with independent Neon and Carbon assessments."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agy-pr-review/scripts"))
import review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("idea", help="Question, proposal or planning decision")
    parser.add_argument("--context", help="Relevant observations, constraints and sources")
    args = parser.parse_args()
    packet = {"idea": args.idea}
    if args.context:
        packet["context"] = args.context
    return 0 if review.run(review.prepare_packet("investigate", packet)) else 1


if __name__ == "__main__":
    sys.exit(main())
