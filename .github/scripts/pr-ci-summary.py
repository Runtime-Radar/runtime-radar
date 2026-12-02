import io
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlencode
from zipfile import BadZipFile, ZipFile


MARKER = "<!-- runtime-radar-ci-summary -->"
HELM = ".github/workflows/helm-validation.yaml"
CODEQL = ".github/workflows/codeql.yaml"
REPO = os.environ["GITHUB_REPOSITORY"]
WEB = f"{os.environ['GITHUB_SERVER_URL']}/{REPO}"
MAX_SUMMARY_BYTES = 64 * 1024


def api(path, *, query=None, method="GET", body=None, raw=False, paginate=False):
    endpoint = f"repos/{REPO}/{path}"
    if query:
        endpoint += "?" + urlencode(query)
    command = ["gh", "api", "--method", method, endpoint]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    if body is not None:
        command.extend(["--input", "-"])
        body = json.dumps(body).encode()
    result = subprocess.check_output(command, input=body, timeout=30)
    return result if raw else json.loads(result)


def run_status(run):
    if not run:
        return "Waiting for run"
    states = {
        "success": "Passed",
        "failure": "Failed",
        "skipped": "Skipped",
        "cancelled": "Cancelled",
        "timed_out": "Timed out",
    }
    return states.get(run["conclusion"], "In progress" if run["status"] != "completed" else "See logs")


def helm_report(run):
    if not run or run["status"] != "completed":
        return {}, None
    artifacts = api(f"actions/runs/{run['id']}/artifacts")["artifacts"]
    report_name = f"helm-validation-summary-{run['run_attempt']}"
    summary = next((a for a in artifacts if a["name"] == report_name and not a["expired"]), None)
    trivy = next((a for a in artifacts if a["name"] == "trivy-helm-misconfigurations" and not a["expired"]), None)
    if not summary or summary["size_in_bytes"] > MAX_SUMMARY_BYTES:
        return {}, trivy

    # A fork can control artifact contents. Read only the bounded JSON member.
    try:
        archive = api(f"actions/artifacts/{summary['id']}/zip", raw=True)
        with ZipFile(io.BytesIO(archive)) as bundle:
            member = bundle.getinfo("helm-validation-summary.json")
            if member.file_size <= MAX_SUMMARY_BYTES:
                report = json.loads(bundle.read(member))
                if isinstance(report, dict):
                    return report, trivy
    except (BadZipFile, KeyError, ValueError, RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        print("Helm summary artifact could not be read.")
    return {}, trivy


def count(mapping, key):
    value = mapping.get(key) if isinstance(mapping, dict) else None
    return value if type(value) is int and 0 <= value <= 1_000_000 else 0


def codeql_findings(pr, run):
    if not run or run["conclusion"] != "success":
        return "—"
    checks = api(f"commits/{pr['head']['sha']}/check-runs", query={"check_name": "CodeQL"})["check_runs"]
    query = re.compile(rf"\bpr%3A{pr['number']}\b", re.IGNORECASE)
    for check in checks:
        output = check["output"]
        if check["app"]["slug"] != "github-advanced-security" or not query.search(output.get("summary") or ""):
            continue
        title = output.get("title") or ""
        link = f" · [Code scanning]({WEB}/runs/{check['id']})"
        if title.startswith("No new alerts"):
            return "No new alerts in changed code" + link
        alerts = re.search(r"\b(\d+) new alerts?\b", title, re.IGNORECASE)
        if alerts:
            return f"{int(alerts[1])} new alert(s) in changed code" + link
    return "See the CodeQL check for alerts"


def render(pr, helm, codeql):
    report, artifact = helm_report(helm)
    kube = report.get("kubeconform")
    trivy = report.get("trivy")
    kube_findings = "—"
    trivy_findings = "—"
    if isinstance(kube, dict):
        kube_findings = ", ".join(f"{count(kube, key)} {key}" for key in ("valid", "invalid", "errors", "skipped"))
    if isinstance(trivy, dict):
        counts = trivy.get("counts")
        trivy_findings = ", ".join(f"{count(counts, level)} {level.lower()}" for level in
                                   ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"))
        rules = trivy.get("critical_rules")
        if isinstance(rules, list):
            ids = sorted({rule for rule in rules if isinstance(rule, str) and re.fullmatch(r"KSV-\d{4,5}", rule)})
            if ids:
                trivy_findings += ". Critical rules " + ", ".join(f"`{rule}`" for rule in ids[:10])
    if artifact and isinstance(trivy, dict):
        trivy_findings += f" · [Full report]({WEB}/actions/runs/{helm['id']}/artifacts/{artifact['id']})"

    steps = {}
    if helm and helm["status"] == "completed":
        jobs = api(f"actions/runs/{helm['id']}/jobs")["jobs"]
        steps = {step["name"]: run_status(step) for job in jobs if job["name"] == "Kubeconform" for step in job["steps"]}

    def helm_status(name):
        state = steps.get(name, run_status(helm))
        return f"[{state}]({WEB}/actions/runs/{helm['id']})" if helm else state

    codeql_status = run_status(codeql)
    if codeql:
        codeql_status = f"[{codeql_status}]({WEB}/actions/runs/{codeql['id']})"
    return "\n".join([
        MARKER,
        "### CI summary",
        "",
        f"Commit `{pr['head']['sha'][:7]}`",
        "",
        "| Check | Status | Findings |",
        "| --- | --- | --- |",
        f"| Helm lint and template | {helm_status('Lint and render Helm manifests')} | — |",
        f"| Kubeconform | {helm_status('Validate Kubernetes schemas')} | {kube_findings} |",
        f"| Trivy misconfig (report only) | {helm_status('Scan rendered manifests for misconfigurations')} | {trivy_findings} |",
        f"| CodeQL (Go and JS/TS) | {codeql_status} | {codeql_findings(pr, codeql)} |",
        "",
        "Image CVE scanning runs with the release workflow.",
    ])


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    trigger = event["workflow_run"]
    source = trigger.get("head_repository")
    if trigger["event"] != "pull_request" or not source or trigger["path"] not in {HELM, CODEQL}:
        return

    branch = trigger["head_branch"]
    sha = trigger["head_sha"]
    pulls = api("pulls", query={"state": "open", "head": f"{source['owner']['login']}:{branch}"})
    matching = [p for p in pulls if p["head"]["repo"]["id"] == source["id"] and p["head"]["sha"] == sha]
    if len(matching) != 1:
        return
    pr = matching[0]

    candidates = api("actions/runs", query={
        "event": "pull_request", "head_sha": sha, "branch": branch, "per_page": 100,
    })["workflow_runs"]
    runs = {}
    for run in candidates:
        if run["path"] in {HELM, CODEQL} and (run.get("head_repository") or {}).get("id") == source["id"]:
            runs.setdefault(run["path"], run)
    body = render(pr, runs.get(HELM), runs.get(CODEQL))

    number = pr["number"]
    comments = api(f"issues/{number}/comments", query={"per_page": 100}, paginate=True)
    previous = next((c for page in comments for c in page
                     if c["user"]["login"] == "github-actions[bot]" and c["body"].startswith(MARKER)), None)
    current = api(f"pulls/{number}")
    if current["state"] != "open" or current["head"]["sha"] != sha:
        return
    if previous is None:
        api(f"issues/{number}/comments", method="POST", body={"body": body})
    elif previous["body"] != body:
        api(f"issues/comments/{previous['id']}", method="PATCH", body={"body": body})


if __name__ == "__main__":
    main()
