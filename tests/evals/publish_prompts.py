"""Publish the repository's agent prompt files to the Opik prompt library."""

from os import getenv
from pathlib import Path

import httpx


PROMPTS_DIR = Path(__file__).resolve().parents[2] / "src" / "agents" / "prompts"


def main() -> int:
    url = (getenv("OPIK_URL_OVERRIDE") or "http://localhost:5173/api").rstrip("/")
    project = getenv("OPIK_PROJECT_NAME") or "travel-assistant-evals"
    headers = {"Comet-Workspace": getenv("OPIK_WORKSPACE") or "default"}
    if api_key := getenv("OPIK_API_KEY"):
        headers["Authorization"] = api_key

    try:
        with httpx.Client(base_url=url + "/", headers=headers, timeout=20) as client:
            for path in sorted(PROMPTS_DIR.iterdir()):
                if path.suffix not in {".md", ".og"}:
                    continue
                response = client.post("v1/private/prompts/versions", json={
                    "name": path.name,
                    "project_name": project,
                    "template_structure": "text",
                    "version": {
                        "template": path.read_text(encoding="utf-8"),
                        "type": "mustache",
                        "metadata": {"source": f"src/agents/prompts/{path.name}"},
                    },
                })
                version = response.raise_for_status().json()
                print(f"{path.name}: {version['commit']}")
    except httpx.HTTPStatusError as exc:
        print(f"Opik prompt publishing failed (HTTP {exc.response.status_code}).")
        return 1
    except (OSError, httpx.RequestError, ValueError, KeyError) as exc:
        print(f"Opik prompt publishing failed ({type(exc).__name__}).")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
