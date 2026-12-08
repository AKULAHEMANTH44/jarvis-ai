"""Phase 12 Structured Reflection & Safe Failure Recovery Engine.

After each step and upon plan completion:
1. Compares actual output & verification checks against expected output.
2. Identifies incomplete, failed, or skipped work.
3. Determines whether recovery is safe (NEVER auto-retries destructive / HIGH-risk ops).
4. Proposes safe alternative/prerequisite recovery steps when replanning.
5. Produces a concise, user-facing final verification report without exposing
   hidden chain-of-thought or private internal reasoning.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

DESTRUCTIVE_OR_SENSITIVE_TOOLS = frozenset(
    {
        "delete_path",
        "organize_folder_apply",
        "move_path",
        "propose_installation",
        "open_url",
        "mobile_queue_action",
        "run_project_tests",
    }
)


def is_destructive_or_high_risk(tool_id: str, args: Dict[str, Any], risk_level: str) -> bool:
    """Return True if an operation must NEVER be auto-retried after a failure."""
    if tool_id in DESTRUCTIVE_OR_SENSITIVE_TOOLS:
        return True
    if str(risk_level).lower() == "high":
        return True
    if bool(args.get("overwrite")):
        return True
    return False


@dataclass
class StepReflection:
    step_id: str
    tool_id: str
    status: str
    expected_output: str
    actual_outcome: str
    verified: bool
    safe_to_retry: bool
    safe_to_replan: bool
    suggested_recovery_action: Optional[str] = None
    explanation: str = ""
    limitations: List[str] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ReflectionEngine:
    """Evaluates step and plan outcomes and proposes safe non-destructive recovery plans."""

    def reflect_step(
        self,
        *,
        step_id: str,
        tool_id: str,
        args: Dict[str, Any],
        risk_level: str,
        status: str,
        expected_output: str,
        output: Optional[Dict[str, Any]],
        verification: Optional[Dict[str, Any]],
        error: Optional[str],
    ) -> StepReflection:
        destructive = is_destructive_or_high_risk(tool_id, args, risk_level)
        verified = bool(isinstance(verification, dict) and verification.get("verified"))
        limitations: List[str] = []

        if status == "completed":
            if tool_id == "create_project":
                limitations.append("Project scaffold files exist on disk, but application tests have not been executed in this step.")
            elif tool_id == "open_url":
                limitations.append("Browser launch was initiated only; external webpage content was not retrieved or analyzed.")
            actual = (
                verification.get("summary", "Verified complete.")
                if isinstance(verification, dict)
                else "Operation completed."
            )
            return StepReflection(
                step_id=step_id,
                tool_id=tool_id,
                status=status,
                expected_output=expected_output,
                actual_outcome=actual,
                verified=verified or verification is None,
                safe_to_retry=False,
                safe_to_replan=False,
                explanation=f"Step '{step_id}' ({tool_id}) matched expected outcome.",
                limitations=limitations,
            )

        if status == "awaiting_approval":
            return StepReflection(
                step_id=step_id,
                tool_id=tool_id,
                status=status,
                expected_output=expected_output,
                actual_outcome="Paused pending explicit user approval.",
                verified=False,
                safe_to_retry=False,
                safe_to_replan=False,
                suggested_recovery_action="Approve or deny the pending permission request.",
                explanation=f"Step '{step_id}' requires user consent before execution.",
            )

        if status == "failed":
            err_lower = (error or "").lower()
            recovery_hint: Optional[str] = None
            safe_replan = False

            if destructive:
                recovery_hint = "Manual review required — destructive or high-risk operations are never automatically retried."
            elif tool_id == "create_file" and ("no such file" in err_lower or "parent" in err_lower or "not found" in err_lower):
                recovery_hint = "Create missing parent directory first, then re-run file creation."
                safe_replan = True
            elif tool_id in ("read_document", "summarize_folder") and ("not found" in err_lower or "does not exist" in err_lower):
                recovery_hint = "Search the approved workspace to locate the correct path or ask user for clarification."
                safe_replan = True
            else:
                recovery_hint = "Inspect the failure error, verify parameters, and retry non-destructive step if appropriate."
                safe_replan = not destructive

            return StepReflection(
                step_id=step_id,
                tool_id=tool_id,
                status=status,
                expected_output=expected_output,
                actual_outcome=f"Failed: {error or 'unknown error'}",
                verified=False,
                safe_to_retry=not destructive,
                safe_to_replan=safe_replan,
                suggested_recovery_action=recovery_hint,
                explanation=f"Step '{step_id}' ({tool_id}) did not achieve expected output: {error or 'verification failed'}.",
                limitations=["Auto-retry disabled for destructive/high-risk actions."] if destructive else [],
            )

        return StepReflection(
            step_id=step_id,
            tool_id=tool_id,
            status=status,
            expected_output=expected_output,
            actual_outcome=f"Step ended with status '{status}'.",
            verified=False,
            safe_to_retry=False,
            safe_to_replan=False,
            explanation=f"Step '{step_id}' is currently '{status}'.",
        )

    def propose_recovery_steps(
        self,
        *,
        failed_step_id: str,
        tool_id: str,
        args: Dict[str, Any],
        risk_level: str,
        error: Optional[str],
        approved_root: Optional[str],
    ) -> Optional[List[Dict[str, Any]]]:
        """Build safe, non-destructive recovery step definitions for a failed step."""
        if is_destructive_or_high_risk(tool_id, args, risk_level):
            return None

        err_lower = (error or "").lower()
        # Case 1: Missing parent directory on create_file -> create parent folder then retry create_file
        if tool_id == "create_file" and "file_path" in args and ("not found" in err_lower or "no such" in err_lower or "parent" in err_lower):
            parent = str(Path(args["file_path"]).parent)
            prep_id = f"{failed_step_id}-mkdir"
            retry_id = f"{failed_step_id}-retry"
            return [
                {
                    "step_id": prep_id,
                    "title": f"Create missing parent folder '{Path(parent).name}'",
                    "agent_role": "filesystem",
                    "tool_id": "create_folder",
                    "args": {"folder_path": parent},
                    "priority": 15,
                    "expected_output": f"Directory exists at {parent}",
                },
                {
                    "step_id": retry_id,
                    "title": f"Retry creating '{Path(args['file_path']).name}'",
                    "agent_role": "filesystem",
                    "tool_id": "create_file",
                    "args": dict(args),
                    "depends_on": [prep_id],
                    "priority": 20,
                    "expected_output": f"File exists at {args['file_path']}",
                },
            ]

        # Case 2: Missing file on read_document -> run non-destructive search_files inside parent/root
        if tool_id == "read_document" and "file_path" in args and ("not found" in err_lower or "does not exist" in err_lower):
            target = Path(args["file_path"])
            search_root = str(target.parent) if target.parent.exists() else (approved_root or "")
            if search_root:
                return [
                    {
                        "step_id": f"{failed_step_id}-locate",
                        "title": f"Search approved workspace for '{target.name}'",
                        "agent_role": "filesystem",
                        "tool_id": "search_files",
                        "args": {"root_dir": search_root, "name_pattern": f"*{target.stem}*"},
                        "priority": 15,
                        "expected_output": f"List of candidate paths matching {target.name}",
                    }
                ]

        # Case 3: Missing folder on summarize_folder -> create non-destructive root summary
        if tool_id == "summarize_folder" and approved_root and ("not found" in err_lower or "does not exist" in err_lower):
            return [
                {
                    "step_id": f"{failed_step_id}-fallback-summary",
                    "title": "Inspect approved workspace root to locate available folders",
                    "agent_role": "filesystem",
                    "tool_id": "summarize_folder",
                    "args": {"folder_path": approved_root},
                    "priority": 15,
                    "expected_output": f"Directory summary of {approved_root}",
                }
            ]

        return None

    def build_final_verification_report(
        self,
        *,
        plan_id: str,
        status: str,
        source: str,
        steps: List[Dict[str, Any]],
        reflections: List[Dict[str, Any]],
        created_artifacts: List[str],
        replan_count: int,
    ) -> Dict[str, Any]:
        completed = [s for s in steps if s["status"] == "completed"]
        failed = [s for s in steps if s["status"] == "failed"]
        skipped = [s for s in steps if s["status"] == "skipped"]
        cancelled = [s for s in steps if s["status"] == "cancelled"]
        awaiting = [s for s in steps if s["status"] == "awaiting_approval"]
        verified_count = sum(
            1 for s in completed if isinstance(s.get("verification"), dict) and s["verification"].get("verified")
        )
        all_limitations: List[str] = []
        for r in reflections:
            for lim in r.get("limitations", []) or []:
                if lim not in all_limitations:
                    all_limitations.append(lim)
        if source == "deterministic_offline":
            all_limitations.append("Plan used deterministic offline coordination (not local LLM reasoning).")

        return {
            "plan_id": plan_id,
            "outcome": status,
            "verified": status == "completed" and len(failed) == 0 and len(awaiting) == 0,
            "counts": {
                "total": len(steps),
                "completed": len(completed),
                "verified_with_checks": verified_count,
                "failed": len(failed),
                "skipped": len(skipped),
                "cancelled": len(cancelled),
                "awaiting_approval": len(awaiting),
            },
            "replan_count": replan_count,
            "created_artifacts": list(created_artifacts),
            "limitations": all_limitations,
            "summary": (
                f"Outcome: {status}. {len(completed)}/{len(steps)} step(s) completed "
                f"({verified_count} with explicit verification checks), {len(failed)} failed, "
                f"{len(awaiting)} awaiting approval."
            ),
            "generated_at": time.time(),
        }
