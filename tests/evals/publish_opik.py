"""Publish a synthetic eval report to Opik without rerunning the agents."""

import argparse
from datetime import datetime
from hashlib import sha256
import json
from os import getenv
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import UUID

import httpx

from .run import SCHEMA_VERSION, Verdict
from .suite import Case, Trace, load_cases

DEFAULT_URL = "https://www.comet.com/opik/api"
DEFAULT_PROJECT = "travel-assistant-evals"


def uuid7(timestamp: bytes, entropy: bytes) -> str:
    # Python 3.13 lacks uuid.uuid7. Opik uses v7 UUIDs as sortable IDs.
    encoded = bytearray(timestamp + entropy[:10])
    encoded[6] = (encoded[6] & 0x0F) | 0x70
    encoded[8] = (encoded[8] & 0x3F) | 0x80
    return str(UUID(bytes=bytes(encoded)))


def case_score(result: dict, experiment_item_id: str) -> dict:
    failures = [reason for turn in result["turns"] for reason in turn["failures"]]
    scores = [{"name": "deterministic_pass", "value": int(not failures), "source": "sdk"}]
    if result["status"] != "error":
        scores.append({"name": "case_pass", "value": int(result["status"] == "passed"), "source": "sdk"})
    scores.extend(
        {"name": verdict["rubric"], "value": int(verdict["passed"]), "reason": verdict["reason"], "source": "sdk"}
        for verdict in result["judge"]
    )
    return {
        "dataset_item_id": experiment_item_id,
        "evaluate_task_result": {
            "status": result["status"],
            "turns": result["turns"],
            "judge_model": result.get("judge_model"),
            "judge_error": result["judge_error"],
            "judge_usage": result["judge_usage"],
        },
        "feedback_scores": scores,
    }


def published_items(client: httpx.Client, dataset_id: UUID, experiment_id: str, size: int) -> set[str]:
    response = client.get(
        f"v1/private/datasets/{dataset_id}/items/experiments/items",
        params={"experiment_ids": json.dumps([experiment_id]), "size": size},
    )
    return {
        row["dataset_item_id"]
        for row in response.raise_for_status().json()["content"]
        if any(item["experiment_id"] == experiment_id for item in row["experiment_items"])
    }


def publish_report(client: httpx.Client, report: dict, project: str, workspace: str) -> dict[str, str]:
    canonical = {case.id: case.model_dump(mode="json") for case in load_cases("regression")}
    results = report["cases"]
    if (
        report["schema_version"] != SCHEMA_VERSION or not results
        or report["profile"] not in {"smoke", "regression", "quality"}
        or len({entry["case"]["id"] for entry in results}) != len(results)
        or any(
            canonical.get(entry["case"]["id"]) != Case.model_validate(entry["case"]).model_dump(mode="json")
            for entry in results
        )
    ):
        raise ValueError("Expected a report for the current synthetic eval suite.")
    for result in results:
        if result["status"] not in {"passed", "failed", "error"} or len(result["turns"]) != len(result["case"]["turns"]):
            raise ValueError("Expected a status and a result for every eval turn.")
        for turn in result["turns"]:
            if not isinstance(turn["failures"], list) or any(not isinstance(item, str) for item in turn["failures"]):
                raise ValueError("Expected a list of eval failures.")
            Trace.model_validate(turn["trace"])
        for verdict in result["judge"]:
            Verdict.model_validate(verdict)
        if result["status"] == "passed" and (
            any(turn["failures"] for turn in result["turns"])
            or any(not verdict["passed"] for verdict in result["judge"])
            or result["judge_error"]
        ):
            raise ValueError("A passing case cannot contain eval failures.")
        # Validate the fields needed to construct the upload before making any changes in Opik.
        case_score(result, "")

    timestamp = datetime.fromisoformat(report["timestamp"])
    if timestamp.utcoffset() is None or timestamp.timestamp() < 0:
        raise ValueError("Expected an eval timestamp with a time zone.")

    fingerprint = sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()[:12]
    dataset_name = f"travel-assistant-{fingerprint}"
    identity = {"dataset_name": dataset_name, "project_name": project}
    dataset = client.post("v1/private/datasets/retrieve", json=identity)
    if dataset.status_code == 404:
        created = client.post("v1/private/datasets", json={"name": dataset_name, "project_name": project})
        if created.status_code != 409:
            created.raise_for_status()
        dataset = client.post("v1/private/datasets/retrieve", json=identity)
    dataset_id = UUID(dataset.raise_for_status().json()["id"])
    item_ids = {
        case_id: uuid7(dataset_id.bytes[:6], sha256(dataset_id.bytes + case_id.encode()).digest())
        for case_id in canonical
    }
    client.put("v1/private/datasets/items", json={
        "dataset_id": str(dataset_id),
        "items": [
            {"id": item_ids[case_id], "source": "manual", "data": case}
            for case_id, case in canonical.items()
        ],
    }).raise_for_status()

    report_content = {key: value for key, value in report.items() if key != "opik"}
    digest = sha256(dataset_id.bytes + json.dumps(report_content, sort_keys=True).encode()).digest()
    experiment_id = uuid7(int(timestamp.timestamp() * 1000).to_bytes(6, "big"), digest)
    commit = getenv("GITHUB_SHA", "")[:12]
    experiment_name = f"{report['profile']} · {report['timestamp']}"
    if commit:
        experiment_name += f" · {commit}"
    existing = client.get(f"v1/private/experiments/{experiment_id}")
    uploaded = set()
    if existing.status_code == 404:
        response = client.post("v1/private/experiments", json={
            **identity,
            "id": experiment_id,
            "name": experiment_name,
            "metadata": {
                key: report.get(key) for key in (
                    "profile", "agent_model", "judge_provider", "judge_model", "advanced_judge_model",
                    "replayed", "agent_trace_usage", "judge_usage_this_run", "judge_usage_by_model",
                )
            } | {"commit": commit or None},
        })
        if response.status_code == 409:
            uploaded = published_items(client, dataset_id, experiment_id, len(results))
        else:
            response.raise_for_status()
    else:
        existing.raise_for_status()
        uploaded = published_items(client, dataset_id, experiment_id, len(results))
    items = [
        case_score(result, item_id)
        for result in results
        if (item_id := item_ids[result["case"]["id"]]) not in uploaded
    ]
    if items:
        client.put("v1/private/experiments/items/bulk", json={
            **identity,
            "experiment_id": experiment_id,
            "experiment_name": experiment_name,
            "items": items,
        }).raise_for_status()

    ui_url = str(client.base_url).rstrip("/").removesuffix("/api")
    query = urlencode({"experiments": json.dumps([experiment_id])})
    return {
        "experiment_id": experiment_id,
        "url": f"{ui_url}/{quote(workspace, safe='')}/experiments/{dataset_id}/compare?{query}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    url = (getenv("OPIK_URL_OVERRIDE") or DEFAULT_URL).rstrip("/")
    workspace = getenv("OPIK_WORKSPACE") or "default"
    api_key = getenv("OPIK_API_KEY")
    if url == DEFAULT_URL and (not api_key or not getenv("OPIK_WORKSPACE")):
        parser.error("Set OPIK_API_KEY and OPIK_WORKSPACE for Opik Cloud.")
    parsed_url = urlsplit(url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname or parsed_url.username or parsed_url.query or parsed_url.fragment:
        parser.error("OPIK_URL_OVERRIDE must be a plain HTTP(S) API URL.")
    headers = {"Comet-Workspace": workspace}
    if api_key:
        headers["Authorization"] = api_key

    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if report.get("opik"):
            print(f"Opik experiment: {report['opik']['url']}")
            return 0
        with httpx.Client(base_url=url + "/", headers=headers, timeout=20) as client:
            report["opik"] = publish_report(client, report, getenv("OPIK_PROJECT_NAME") or DEFAULT_PROJECT, workspace)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except httpx.HTTPStatusError as exc:
        parser.exit(1, f"Opik publishing failed (HTTP {exc.response.status_code}).\n")
    except (OSError, ValueError, KeyError, TypeError, httpx.RequestError) as exc:
        parser.exit(1, f"Opik publishing failed ({type(exc).__name__}).\n")
    print(f"Opik experiment: {report['opik']['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
