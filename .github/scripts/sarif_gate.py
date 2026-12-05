#!/usr/bin/env python3
"""SAST gate for SARIF reports (CodeQL).

Exits with code 1 when a report contains a finding whose security-severity
is at or above the threshold (default 9.0, i.e. "Critical" on the CVSS
scale used by CodeQL and GitHub). Writes a summary to $GITHUB_STEP_SUMMARY
and error annotations to the job log.
"""

import argparse
import json
import os
import sys
from pathlib import Path

BANDS = [(9.0, "Critical"), (7.0, "High"), (4.0, "Medium"), (0.1, "Low")]
ORDER = ["Critical", "High", "Medium", "Low", "Unrated"]


def band(score):
    if score is not None:
        for minimum, name in BANDS:
            if score >= minimum:
                return name
    return "Unrated"


def rule_scores(run):
    """security-severity of every rule (CodeQL keeps its rules in tool.extensions)."""
    tool = run.get("tool", {})
    scores = {}
    for component in [tool.get("driver", {}), *tool.get("extensions", [])]:
        for rule in component.get("rules", []):
            raw = rule.get("properties", {}).get("security-severity")
            if raw is not None:
                scores[rule.get("id")] = float(raw)
    return scores


def read_findings(paths):
    found = []
    for path in paths:
        sarif = json.loads(path.read_text(encoding="utf-8"))
        for run in sarif.get("runs", []):
            scores = rule_scores(run)
            for result in run.get("results", []):
                if result.get("suppressions"):
                    continue  # suppressed in source: not counted
                rule_id = result.get("ruleId") or result.get("rule", {}).get("id", "?")
                location = (result.get("locations") or [{}])[0].get("physicalLocation", {})
                found.append(
                    {
                        "rule": rule_id,
                        "score": scores.get(rule_id),
                        "file": location.get("artifactLocation", {}).get("uri", "?"),
                        "line": location.get("region", {}).get("startLine"),
                        "message": result.get("message", {}).get("text", ""),
                    }
                )
    return found


def summary(findings, blocking, threshold):
    counts = {name: 0 for name in ORDER}
    for f in findings:
        counts[band(f["score"])] += 1
    lines = ["## SAST result (CodeQL)", "", "| Severity | Count |", "|---|---|"]
    lines += [f"| {name} | {counts[name]} |" for name in ORDER]
    lines.append("")
    if not blocking:
        lines.append(f"Gate passed: no findings with security-severity >= {threshold}.")
        return "\n".join(lines) + "\n"
    lines += [
        f"**Gate failed: {len(blocking)} finding(s) with security-severity >= {threshold}.**",
        "",
        "| Rule | Score | Location | Message |",
        "|---|---|---|---|",
    ]
    for f in blocking:
        text = f["message"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{f['rule']}` | {f['score']} | `{f['file']}:{f['line']}` | {text} |")
    return "\n".join(lines) + "\n"


def annotate(f):
    message = f["message"].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    where = f"file={f['file']}" + (f",line={f['line']}" if f["line"] else "")
    print(f"::error {where},title={f['rule']} ({f['score']})::{message}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sarif_dir", type=Path, help="directory containing .sarif files")
    parser.add_argument("--min-score", type=float, default=9.0)
    args = parser.parse_args()

    files = sorted(args.sarif_dir.glob("*.sarif"))
    if not files:
        print(f"No SARIF files in {args.sarif_dir}", file=sys.stderr)
        return 2

    findings = read_findings(files)
    blocking = [f for f in findings if f["score"] is not None and f["score"] >= args.min_score]

    report = summary(findings, blocking, args.min_score)
    print(report)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(report)
    for f in blocking:
        annotate(f)
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
