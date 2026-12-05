"""DAST gate: fails the job on critical dynamic-scan findings.

Reads the three reports the DAST job writes and blocks when:
- Wapiti found any vulnerability (only its XSS and SQL injection modules run);
- ZAP Baseline raised an alert at or above ZAP_FAIL_RISK (default 3 = High,
  ZAP's highest level; ZAP has no "Critical");
- the IDOR test let a forbidden request through (2xx) or got an unexpected answer.

Wapiti anomalies (e.g. HTTP 500) and lower ZAP risks are reported, not blocking.
A missing report also fails the gate: without it there is no evidence the scan ran.

Writes a table to $GITHUB_STEP_SUMMARY and error annotations to the job log.
Exit code: 0 = passed, 1 = blocking findings, 2 = a report is missing or unreadable.

Usage: python3 dast_gate.py <reports dir>
"""

import json
import os
import pathlib
import sys

ZAP_RISKS = {3: "High", 2: "Medium", 1: "Low", 0: "Informational"}


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def wapiti(report):
    found = {name: items for name, items in report.get("vulnerabilities", {}).items() if items}
    anomalies = sum(len(items) for items in report.get("anomalies", {}).values())
    blocking = [
        f"Wapiti: {name} in {item.get('method')} {item.get('path')} (parameter {item.get('parameter')})"
        for name, items in found.items()
        for item in items
    ]
    detail = ", ".join(f"{name}: {len(items)}" for name, items in found.items()) or "none"
    return blocking, f"vulnerabilities: {detail}; anomalies (not blocking): {anomalies}"


def zap(report, fail_risk):
    counts = {name: 0 for name in ZAP_RISKS.values()}
    blocking = []
    for site in report.get("site", []):
        for alert in site.get("alerts", []):
            risk = int(alert.get("riskcode", 0))
            counts[ZAP_RISKS.get(risk, "Informational")] += 1
            if risk >= fail_risk:
                blocking.append(f"ZAP: {alert.get('alert')} [{alert.get('pluginid')}] risk {ZAP_RISKS[risk]}")
    detail = ", ".join(f"{name}: {n}" for name, n in counts.items())
    return blocking, f"alert types by risk: {detail}"


def idor(report):
    blocking = [
        f"IDOR: {r['actor']} {r['attempt']} -> {r['status']} ({r['result']})"
        for r in report.get("results", [])
        if r.get("result") != "denied"
    ]
    counts = report.get("counts", {})
    detail = (
        f"{len(report.get('results', []))} forbidden requests: {counts.get('denied', 0)} denied, "
        f"{counts.get('IDOR', 0)} allowed, {counts.get('unexpected', 0)} unexpected"
    )
    return blocking, detail


def main(reports_dir):
    base = pathlib.Path(reports_dir)
    fail_risk = int(os.environ.get("ZAP_FAIL_RISK", "3"))
    checks = [
        ("Wapiti", "XSS, SQL injection", "wapiti.json", wapiti),
        ("ZAP Baseline", f"alerts with risk >= {ZAP_RISKS.get(fail_risk, fail_risk)}", "zap-baseline.json",
         lambda r: zap(r, fail_risk)),
        ("IDOR test", "broken access control", "idor.json", idor),
    ]
    rows, blocking, missing = [], [], []
    for tool, scope, filename, judge in checks:
        report = load(base / filename)
        if report is None:
            missing.append(filename)
            rows.append(f"| {tool} | {scope} | report `{filename}` missing | **FAIL** |")
            continue
        found, detail = judge(report)
        blocking += found
        rows.append(f"| {tool} | {scope} | {detail} | {'**FAIL**' if found else 'pass'} |")

    passed = not blocking and not missing
    lines = [
        "## DAST gate",
        "",
        "| Tool | Checks | Result | Gate |",
        "|---|---|---|---|",
        *rows,
        "",
        "**Gate passed.**" if passed else "**Gate failed:**",
    ]
    lines += [f"- {item}" for item in blocking]
    lines += [f"- report missing: `{name}` (the scan did not finish)" for name in missing]
    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    for item in blocking:
        print(f"::error title=DAST gate::{item}")
    for name in missing:
        print(f"::error title=DAST gate::report missing: {name}")
    if missing:
        return 2
    return 1 if blocking else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.exit(main(sys.argv[1]))
