"""HAB's LLM judge (gpt-5.4) served by AWS Bedrock (global.openai.gpt-5.4) instead of OpenAI / Stanford / OpenRouter.

Decided 2026-11-11: run the gpt-5.4 judge on Bedrock. Same model, prompt, system text, max tokens, 3-vote majority
and retries as HAB's own routes (harness/evaluators/llm_judge.py); only the transport changes. Installed in-process by
run_task.py before HAB's run_benchmark.main(), so HAB's code stays unchanged; the run records the judge as
backend "bedrock", model global.openai.gpt-5.4.
"""
from __future__ import annotations

import os
import time

JUDGE_MODEL_ID = os.environ.get("HAB_BEDROCK_JUDGE_MODEL", "global.openai.gpt-5.4")
GPT54_ALIASES = {"gpt-5.4", "openai/gpt-5.4", "openrouter-gpt-5.4"}
SYSTEM_TEXT = ("You are a grader. Return strict JSON with keys "
               "score, reasoning, evidence_quote (score must be 0 or 1). "
               "Use only evidence from <STUDENT_SUBMISSION>.")  # llm_judge.py's system text, verbatim

_client = None


def _bedrock():
    global _client
    if _client is None:
        import boto3
        from botocore.config import Config as BotoConfig
        _client = boto3.client("bedrock-runtime", region_name=os.environ.get("AWS_REGION") or "us-east-1",
                               config=BotoConfig(read_timeout=180, retries={"max_attempts": 6, "mode": "adaptive"}))
    return _client


def install():
    import run_benchmark
    from harness import reproducibility
    from harness.evaluators import llm_judge

    def _call_llm(self, prompt: str) -> str:
        if (self.model or "").lower() not in GPT54_ALIASES:
            raise llm_judge.JudgeUnavailableError(f"Bedrock judge serves gpt-5.4 only, not {self.model!r}")
        self._request_model = f"bedrock/{JUDGE_MODEL_ID}"
        last = None
        for attempt in range(self.max_retries + 1):
            try:
                response = _bedrock().converse(
                    modelId=JUDGE_MODEL_ID, system=[{"text": SYSTEM_TEXT}],
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"maxTokens": self.max_tokens})
                usage = response.get("usage") or {}
                _record_usage(usage)
                texts = [b["text"] for b in response["output"]["message"]["content"] if b.get("text")]
                return "\n".join(texts).strip() or "[EMPTY]"
            except Exception as e:  # throttling / transient; botocore already retried
                last = e
                time.sleep(self.backoff_seconds * (attempt + 1))
        raise llm_judge.JudgeUnavailableError(f"Bedrock judge failed after {self.max_retries + 1} attempts: {last}")

    llm_judge.LLMJudge._call_llm = _call_llm
    original = reproducibility._judge_settings

    def _judge_settings():
        judge = original()
        judge.update({"backend": "bedrock", "model": JUDGE_MODEL_ID})
        return judge

    reproducibility._judge_settings = _judge_settings
    run_benchmark._judge_settings = _judge_settings


USAGE_FILE = os.environ.get("HAB_JUDGE_USAGE_FILE")


def _record_usage(usage: dict):
    """Append each judge call's tokens (JSON lines) for the cost metric, when HAB_JUDGE_USAGE_FILE is set."""
    if not USAGE_FILE:
        return
    import json
    with open(USAGE_FILE, "a") as f:
        f.write(json.dumps({"t": time.time(), "model": JUDGE_MODEL_ID, "input_tokens": usage.get("inputTokens", 0),
                            "output_tokens": usage.get("outputTokens", 0)}) + "\n")
