"""Opt-in synthetic Gemini probes. Run in the terminal that already has the key.

No raw provider error messages, response bodies, credentials or project IDs are
printed. Each version checks model metadata, basic generation, then the exact
production structured request. No fallback model or API version is selected.
"""

import argparse
import asyncio
import json
import os
from importlib.metadata import version

import httpx
import httpx2
from google import genai
from google.genai import errors, types

from . import gemini_client as ai


SYNTHETIC_PROMPT = "Track my \u20b92,499 headphone refund"


async def _probe(client, model: str, config: types.GenerateContentConfig, prompt: str) -> tuple[dict, object]:
    try:
        result = await asyncio.wait_for(client.models.generate_content(
            model=model, contents=prompt, config=config,
        ), timeout=ai.REQUEST_TIMEOUT_SECONDS)
        return {"result": "accepted"}, result
    except errors.APIError as error:
        failure, _ = ai._provider_error(error)
        return {"result": "failed", **failure.safe_diagnostics(),
                "provider_hints": ai._safe_provider_hints(error),
                "minimum_timeout_seconds": ai._safe_timeout_minimum(error)}, None
    except (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException):
        failure = ai.AITimeoutError("Probe timed out.", provider_category="timeout")
    except (httpx.TransportError, httpx2.TransportError):
        failure = ai.AIProviderError("Probe transport failed.", provider_category="network")
    except Exception as error:
        failure = ai._sdk_error(error)
    return {"result": "failed", **failure.safe_diagnostics()}, None


async def diagnose(api_versions: tuple[str, ...] = ("v1", "v1beta")) -> dict:
    """Use only fixed synthetic inputs; consume key/model from this process's env."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "").strip()
    report = {"sdk": version("google-genai"), "pydantic": version("pydantic"),
              "production_api_version": "v1", "versions": {}}
    if not api_key or not ai._MODEL_ID.fullmatch(model):
        report["configuration"] = "Set GEMINI_API_KEY and a valid GEMINI_MODEL in this same terminal."
        return report
    for api_version in api_versions:
        checks = {}
        report["versions"][api_version] = checks
        try:
            with genai.Client(api_key=api_key, enterprise=False, http_options=types.HttpOptions(
                api_version=api_version, timeout=ai.REQUEST_TIMEOUT_SECONDS * 1000,
                retry_options=types.HttpRetryOptions(attempts=1),
            )) as owner:
                async with owner.aio as client:
                    try:
                        metadata = await asyncio.wait_for(client.models.get(model=model), timeout=ai.REQUEST_TIMEOUT_SECONDS)
                        checks["model_access"] = {"result": "accepted", "generate_content_advertised": "generateContent" in (metadata.supported_actions or [])}
                    except errors.APIError as error:
                        failure, _ = ai._provider_error(error)
                        checks["model_access"] = {"result": "failed", **failure.safe_diagnostics()}
                    except Exception as error:
                        checks["model_access"] = {"result": "failed", **ai._sdk_error(error).safe_diagnostics()}
                    checks["basic"], _ = await _probe(client, model, types.GenerateContentConfig(),
                                                    "Reply with LIFEANCHOR_OK. No tools or personal data.")
                    if checks["basic"]["result"] != "accepted":
                        checks["structured"] = {"result": "not_run", "reason": "basic_failed"}
                        continue
                    checks["structured"], result = await _probe(
                        client, model, ai._intent_generation_config(),
                        json.dumps({"untrusted_user_prompt": SYNTHETIC_PROMPT}, ensure_ascii=True),
                    )
                    if result is not None:
                        try:
                            ai._parse_response(result, SYNTHETIC_PROMPT)
                            checks["local_validation"] = {"result": "passed"}
                        except ai.AIError as error:
                            checks["local_validation"] = {"result": "failed", **error.safe_diagnostics()}
        except errors.APIError as error:
            failure, _ = ai._provider_error(error)
            checks["client"] = {"result": "failed", **failure.safe_diagnostics()}
        except Exception as error:
            checks["client"] = {"result": "failed", **ai._sdk_error(error).safe_diagnostics()}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Explicitly authorize synthetic provider requests")
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live from the terminal that already contains GEMINI_API_KEY and GEMINI_MODEL")
    report = asyncio.run(diagnose())
    print(json.dumps(report, indent=2))
    checks = report["versions"].get(report["production_api_version"], {})
    return 0 if checks.get("local_validation", {}).get("result") == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
