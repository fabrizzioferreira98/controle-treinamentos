from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]

PHASE_CHOICES = ("pr", "homolog", "pre-release", "post-cutover")
SUITE_TIER_CHOICES = ("minimal", "recommended", "expanded")

PHASE_PYTEST_TARGETS = {
    "pr": {
        "minimal": ["tests/unit", "tests/contract"],
        "recommended": ["tests/unit", "tests/integration", "tests/contract"],
        "expanded": ["tests"],
    },
    "homolog": {
        "minimal": ["tests/unit", "tests/integration", "tests/contract"],
        "recommended": ["tests/unit", "tests/integration", "tests/contract", "tests/ops"],
        "expanded": ["tests"],
    },
    "pre-release": {
        "minimal": ["tests/unit", "tests/integration", "tests/contract", "tests/ops"],
        "recommended": ["tests/unit", "tests/integration", "tests/contract", "tests/ops"],
        "expanded": ["tests"],
    },
    "post-cutover": {
        "minimal": ["tests/integration", "tests/contract"],
        "recommended": ["tests/integration", "tests/contract", "tests/ops"],
        "expanded": ["tests"],
    },
}


def _resolve_python() -> str:
    unix_path = ROOT / ".venv" / "bin" / "python"
    windows_path = ROOT / ".venv" / "Scripts" / "python.exe"
    if unix_path.exists() and os.access(unix_path, os.X_OK):
        return str(unix_path)
    if windows_path.exists() and os.access(windows_path, os.X_OK):
        return str(windows_path)
    return sys.executable


def _run(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> bool:
    print("$", " ".join(shlex.quote(part) for part in cmd))
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    result = subprocess.run(cmd, cwd=str(cwd), env=merged_env)
    return result.returncode == 0


def _require_env(vars_required: list[str]) -> tuple[bool, list[str]]:
    missing = [name for name in vars_required if not (os.getenv(name, "") or "").strip()]
    return len(missing) == 0, missing


def _validate_phase_preconditions(args) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if args.phase == "homolog":
        ok, missing = _require_env(["DATABASE_URL"])
        if not ok:
            errors.append("homolog exige DATABASE_URL.")
            errors.append("faltando: " + ", ".join(missing))
    elif args.phase == "pre-release":
        ok, missing = _require_env(
            [
                "DATABASE_URL",
                "E2E_DATABASE_URL",
                "E2E_LOGIN",
                "E2E_PASSWORD",
                "RELEASE_EVIDENCE_SIGNING_KEY",
            ]
        )
        if not ok:
            errors.append("pre-release exige variáveis de banco, e2e e assinatura.")
            errors.append("faltando: " + ", ".join(missing))
        if not (args.base_url or "").strip():
            errors.append("pre-release exige --base-url para smoke/gates operacionais.")
        if not (args.evidence_manifest or "").strip():
            errors.append("pre-release exige --evidence-manifest.")
    elif args.phase == "post-cutover":
        ok, missing = _require_env(["DATABASE_URL"])
        if not ok:
            errors.append("post-cutover exige DATABASE_URL.")
            errors.append("faltando: " + ", ".join(missing))
        if not (args.base_url or "").strip():
            errors.append("post-cutover exige --base-url para smoke pós-cutover.")
    return len(errors) == 0, errors


def _build_gate_command(args, *, py_exec: str) -> list[str]:
    gate_cmd = [
        py_exec,
        str(ROOT / "scripts" / "release" / "release_gate.py"),
        "--gate-profile",
        "basic",
        "--skip-pytest",
        "--require-domain-regression-matrix",
        "--domain-regression-phase",
        args.phase,
    ]

    if args.allow_dirty_worktree:
        gate_cmd.append("--allow-dirty-worktree")
    if args.allow_cli_secrets:
        gate_cmd.append("--allow-cli-secrets")
    if args.domain_regression_with_hml_smoke:
        gate_cmd.append("--domain-regression-with-hml-smoke")

    if args.phase == "pr":
        gate_cmd.append("--domain-regression-allow-no-e2e")

    if args.phase == "homolog":
        gate_cmd.append("--require-db-consistency")

    if args.phase == "pre-release":
        gate_cmd.extend(
            [
                "--require-db-consistency",
                "--with-e2e",
                "--require-mobile-session-matrix",
                "--require-operational-evidence",
                "--evidence-manifest",
                args.evidence_manifest,
                "--evidence-max-age-hours",
                str(max(1, int(args.evidence_max_age_hours))),
                "--require-regression-checklist",
                "--regression-checklist",
                args.regression_checklist,
                "--require-legacy-decommission-readiness",
            ]
        )
        if args.suite_tier in {"recommended", "expanded"}:
            gate_cmd.append("--require-authenticated-load-matrix")
        if (args.base_url or "").strip():
            gate_cmd.extend(["--base-url", args.base_url.strip()])
        if (args.metrics_token_file or "").strip():
            gate_cmd.extend(["--metrics-token-file", args.metrics_token_file.strip()])
        if (args.metrics_token_env or "").strip():
            gate_cmd.extend(["--metrics-token-env", args.metrics_token_env.strip()])

    if args.phase == "post-cutover":
        gate_cmd.extend(["--require-db-consistency", "--base-url", args.base_url.strip()])

    return gate_cmd


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Orquestra política de testes por fase e integra ao release_gate existente."
    )
    parser.add_argument("--phase", choices=PHASE_CHOICES, required=True)
    parser.add_argument("--suite-tier", choices=SUITE_TIER_CHOICES, default="minimal")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--evidence-manifest", default="")
    parser.add_argument(
        "--regression-checklist",
        default=str(Path("docs") / "operations" / "REGRESSION_AUDIT_CHECKLIST.md"),
    )
    parser.add_argument("--evidence-max-age-hours", type=int, default=24)
    parser.add_argument("--metrics-token-file", default="")
    parser.add_argument("--metrics-token-env", default="METRICS_TOKEN")
    parser.add_argument("--allow-dirty-worktree", action="store_true")
    parser.add_argument("--allow-cli-secrets", action="store_true")
    parser.add_argument("--domain-regression-with-hml-smoke", action="store_true")
    args = parser.parse_args()

    py_exec = _resolve_python()
    pytest_targets = PHASE_PYTEST_TARGETS[args.phase][args.suite_tier]

    print("=== Release Stage Policy ===")
    print(f"phase={args.phase} suite_tier={args.suite_tier}")
    print(f"python={py_exec}")
    print(f"pytest_targets={', '.join(pytest_targets)}")

    preconditions_ok, precondition_errors = _validate_phase_preconditions(args)
    if not preconditions_ok:
        for item in precondition_errors:
            print(f"FAIL: {item}")
        return 1

    pytest_cmd = [py_exec, "-m", "pytest", "-q", *pytest_targets]
    if not _run(pytest_cmd, cwd=ROOT):
        print("FAIL: suíte da fase falhou.")
        return 1

    gate_cmd = _build_gate_command(args, py_exec=py_exec)
    if not _run(gate_cmd, cwd=ROOT):
        print("FAIL: release gate da fase falhou.")
        return 1

    print("PASS: política da fase validada com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

