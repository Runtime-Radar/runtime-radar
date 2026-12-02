import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path


SEVERITIES = ("CRITICAL", "HIGH")
PROFILES = ("primary.yaml", "child.yaml")
MAX_FINDINGS = 50
MAX_LINES_PER_PROFILE = 3


def count(mapping, key):
    value = mapping.get(key) if isinstance(mapping, dict) else None
    return value if type(value) is int and 0 <= value <= 1_000_000 else 0


def format_kubeconform(summary):
    if not isinstance(summary, dict):
        return "No report"
    return ", ".join(f"{count(summary, key)} {key}" for key in ("valid", "invalid", "errors", "skipped"))


def format_trivy_counts(summary):
    if not isinstance(summary, dict):
        return "No report"
    return ", ".join(f"{count(summary.get('counts'), level)} {level.lower()}" for level in SEVERITIES)


def short_text(value, limit):
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def trivy_summary(report):
    counts = Counter()
    locations = defaultdict(set)
    for result in report.get("Results") or []:
        target = Path(result["Target"]).name
        for finding in result.get("Misconfigurations") or []:
            if finding["Status"] != "FAIL":
                continue
            severity = finding["Severity"]
            counts[severity] += 1
            if severity in SEVERITIES and target in PROFILES:
                rule = finding["ID"]
                title = short_text(finding.get("Title"), 100)
                message = short_text(finding.get("Message"), 240)
                line = count(finding.get("CauseMetadata"), "StartLine")
                locations[severity, rule, title, message].add((target, line))

    ordered = sorted(locations, key=lambda key: (SEVERITIES.index(key[0]), key[1:]))
    return {
        "counts": dict(counts),
        "findings_total": len(ordered),
        "findings": [
            {
                "severity": severity, "rule": rule, "title": title, "message": message,
                "locations": [
                    [profile, line]
                    for profile in PROFILES
                    for line in sorted(line for target, line in locations[severity, rule, title, message]
                                       if target == profile)[:MAX_LINES_PER_PROFILE]
                ],
            }
            for severity, rule, title, message in ordered[:MAX_FINDINGS]
        ],
    }


def code_cell(value, limit):
    # Fork artifacts may contain Markdown or mentions. Keep their text inside one table cell.
    text = short_text(value, limit).translate(str.maketrans({"`": "'", "|": "¦", "@": "＠"}))
    return f"`{text}`" if text else "—"


def trivy_table(summary):
    if not isinstance(summary, dict) or not isinstance(summary.get("findings"), list):
        return []
    rows = []
    for finding in summary["findings"][:MAX_FINDINGS]:
        if not isinstance(finding, dict):
            continue
        severity, rule = finding.get("severity"), finding.get("rule")
        if severity not in SEVERITIES or not isinstance(rule, str) or not re.fullmatch(r"KSV-\d{4,5}", rule):
            continue

        locations = []
        raw_locations = finding.get("locations")
        if isinstance(raw_locations, list):
            for item in raw_locations[:MAX_LINES_PER_PROFILE * len(PROFILES)]:
                if isinstance(item, list) and len(item) == 2 and item[0] in PROFILES:
                    profile, line = item
                    location = f"{profile}:{line}" if type(line) is int and 0 < line <= 1_000_000 else profile
                    locations.append(f"`{location}`")
        where = ", ".join(locations) or "—"
        title = code_cell(finding.get("title"), 100)
        message = code_cell(finding.get("message"), 240)
        rows.append(f"| {severity} | `{rule}` {title} | {where} | {message} |")

    if not rows:
        return []
    table = [
        "",
        "#### Trivy misconfig findings",
        "",
        "| Severity | Trivy rule | Rendered manifest | Finding |",
        "| --- | --- | --- | --- |",
        *rows,
    ]
    total = count(summary, "findings_total")
    if total > len(rows):
        table.extend(["", f"Showing {len(rows)} of {total} findings. See the full report for the rest."])
    return table


def read_report(path):
    return json.loads(path.read_text()) if path.is_file() and path.stat().st_size else None


def main():
    folder = Path(os.environ["RUNNER_TEMP"])
    kubeconform = read_report(folder / "kubeconform.json")
    kubeconform = kubeconform.get("summary") if kubeconform is not None else None
    trivy = read_report(folder / "trivy-helm.json")
    trivy = trivy_summary(trivy) if trivy is not None else None

    report = {"kubeconform": kubeconform, "trivy": trivy}
    (folder / "helm-validation-summary.json").write_text(json.dumps(report, ensure_ascii=False))
    lines = [
        "## Helm validation",
        "",
        "| Check | Findings |",
        "| --- | --- |",
        f"| Kubeconform | {format_kubeconform(kubeconform)} |",
        f"| Trivy misconfig | {format_trivy_counts(trivy)} |",
        *trivy_table(trivy),
    ]
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        summary.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
