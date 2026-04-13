from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class RegressionStep:
    name: str
    layer: str
    domains: tuple[str, ...]
    description: str
    command: list[str]
    required_env: tuple[str, ...] = ()
    optional_if_env_missing: bool = False


def _resolve_python() -> str:
    unix_path = ROOT / ".venv" / "bin" / "python"
    windows_path = ROOT / ".venv" / "Scripts" / "python.exe"
    if unix_path.exists() and os.access(unix_path, os.X_OK):
        return str(unix_path)
    if os.name == "nt" and windows_path.exists():
        return str(windows_path)
    if windows_path.exists() and os.access(windows_path, os.X_OK):
        return str(windows_path)
    return sys.executable


def _missing_env(required_env: tuple[str, ...]) -> list[str]:
    return [name for name in required_env if not (os.getenv(name, "") or "").strip()]


def _run_capture(cmd: list[str]) -> tuple[bool, str]:
    result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    output = ((result.stdout or "") + ("\n" + result.stderr if result.stderr else "")).strip()
    return result.returncode == 0, output


def _build_steps(phase: str, *, py_exec: str, with_hml_smoke: bool, base_url: str) -> list[RegressionStep]:
    steps_by_phase: dict[str, list[RegressionStep]] = {
        "pr": [
            RegressionStep(
                name="domain_core_fast",
                layer="unit+integration+contract",
                domains=("M1", "M2", "M3", "M4", "M5"),
                description="Núcleo anti-regressão de domínio canônico.",
                command=[
                    py_exec,
                    "-m",
                    "pytest",
                    "-q",
                    "tests/unit/test_tripulantes_competencia_guards.py",
                    "tests/unit/test_competencia_lifecycle.py",
                    "tests/unit/test_pernoites_domain_policy.py",
                    "tests/unit/test_auth_permissions.py",
                    "tests/unit/test_produtividade_engine.py",
                    "tests/unit/test_services_expiry.py",
                    "tests/integration/test_supertest_regression.py",
                    "tests/contract/test_api_tripulantes_contract.py",
                    "tests/contract/test_api_treinamentos_contract.py",
                    "tests/contract/test_api_relatorios_contract.py",
                    "tests/contract/test_api_training_program_contract.py",
                    "tests/ops/test_db_consistency_tools.py",
                    "tests/ops/test_db_consistency_script.py",
                    "tests/ops/test_domain_backfill_script.py",
                ],
            ),
            RegressionStep(
                name="db_consistency_dry_run",
                layer="structural",
                domains=("STRUCTURAL", "CUTOVER"),
                description="Valida schema + reconciliação por domínio.",
                command=[py_exec, "scripts/database/run_db_consistency.py", "--json"],
                required_env=("DATABASE_URL",),
                optional_if_env_missing=True,
            ),
            RegressionStep(
                name="domain_backfill_dry_run",
                layer="structural",
                domains=("STRUCTURAL", "BACKFILL"),
                description="Executa backfill em dry-run para detectar pendências antes de merge.",
                command=[py_exec, "scripts/database/run_domain_backfill.py", "--json"],
                required_env=("DATABASE_URL",),
                optional_if_env_missing=True,
            ),
        ],
        "homolog": [
            RegressionStep(
                name="domain_core_hml",
                layer="unit+integration+contract",
                domains=("M1", "M2", "M3", "M4", "M5"),
                description="Validação funcional canônica em homologação.",
                command=[
                    py_exec,
                    "-m",
                    "pytest",
                    "-q",
                    "tests/unit",
                    "tests/integration",
                    "tests/contract",
                    "tests/ops",
                ],
            ),
            RegressionStep(
                name="db_consistency_hml",
                layer="structural",
                domains=("STRUCTURAL", "CUTOVER"),
                description="Consistência de banco obrigatória em homologação.",
                command=[py_exec, "scripts/database/run_db_consistency.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
            RegressionStep(
                name="domain_backfill_hml_dry_run",
                layer="structural",
                domains=("STRUCTURAL", "BACKFILL"),
                description="Confirma zero drift de backfill antes do release.",
                command=[py_exec, "scripts/database/run_domain_backfill.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
        ],
        "pre-release": [
            RegressionStep(
                name="domain_full_non_e2e",
                layer="unit+integration+contract+ops",
                domains=("M1", "M2", "M3", "M4", "M5", "STRUCTURAL"),
                description="Suite base obrigatória antes de cutover importante.",
                command=[py_exec, "-m", "pytest", "-q", "tests/unit", "tests/integration", "tests/contract", "tests/ops"],
            ),
            RegressionStep(
                name="domain_e2e_critical",
                layer="e2e",
                domains=("M5", "M6", "CUTOVER"),
                description="Jornadas críticas por canal/sessão e controles de acesso.",
                command=[
                    py_exec,
                    "-m",
                    "pytest",
                    "-q",
                    "tests/e2e/test_critical_journeys.py::test_e2e_multiple_tabs_keep_same_authenticated_session",
                    "tests/e2e/test_critical_journeys.py::test_e2e_mobile_user_agent_authenticated_flow",
                    "tests/e2e/test_critical_journeys.py::test_e2e_session_expired_redirects_to_login",
                    "tests/e2e/test_critical_journeys.py::test_e2e_session_expired_on_programmatic_route_returns_json_401",
                    "-rs",
                ],
                required_env=("E2E_DATABASE_URL", "E2E_LOGIN", "E2E_PASSWORD"),
            ),
            RegressionStep(
                name="db_consistency_pre_release",
                layer="structural",
                domains=("STRUCTURAL", "CUTOVER"),
                description="Bloqueia release se houver inconsistências de domínio.",
                command=[py_exec, "scripts/database/run_db_consistency.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
            RegressionStep(
                name="domain_backfill_pre_release_dry_run",
                layer="structural",
                domains=("STRUCTURAL", "BACKFILL"),
                description="Bloqueia cutover se houver pendência residual de backfill.",
                command=[py_exec, "scripts/database/run_domain_backfill.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
        ],
        "post-cutover": [
            RegressionStep(
                name="post_cutover_domain_sanity",
                layer="integration+contract",
                domains=("M1", "M2", "M3", "M4", "M5"),
                description="Sanidade de comandos canônicos após mudança efetiva.",
                command=[
                    py_exec,
                    "-m",
                    "pytest",
                    "-q",
                    "tests/integration/test_supertest_regression.py",
                    "tests/contract/test_api_tripulantes_contract.py",
                    "tests/contract/test_api_treinamentos_contract.py",
                    "tests/contract/test_api_relatorios_contract.py",
                ],
            ),
            RegressionStep(
                name="db_consistency_post_cutover",
                layer="structural",
                domains=("STRUCTURAL", "CUTOVER"),
                description="Confirma reconciliação estrutural pós-cutover.",
                command=[py_exec, "scripts/database/run_db_consistency.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
            RegressionStep(
                name="domain_backfill_post_cutover_dry_run",
                layer="structural",
                domains=("STRUCTURAL", "BACKFILL"),
                description="Verifica se o domínio permaneceu estável após entrada em produção.",
                command=[py_exec, "scripts/database/run_domain_backfill.py", "--json"],
                required_env=("DATABASE_URL",),
            ),
        ],
    }
    steps = list(steps_by_phase[phase])
    if phase == "homolog" and with_hml_smoke:
        steps.append(
            RegressionStep(
                name="hml_runtime_smoke",
                layer="smoke",
                domains=("M1", "M2", "M3", "M4", "M5", "STRUCTURAL"),
                description="Smoke operacional real em HML (mutações + limpeza).",
                command=[py_exec, "ops/scripts/qa/hml_runtime_polish_smoke.py"],
            )
        )
    if phase == "post-cutover" and base_url:
        steps.append(
            RegressionStep(
                name="post_deploy_smoke_http",
                layer="smoke",
                domains=("M5", "M6", "CUTOVER"),
                description="Smoke HTTP do alvo após cutover.",
                command=[py_exec, "ops/scripts/smoke/post_deploy_smoke.py", "--base-url", base_url],
            )
        )
    return steps


def run_phase(
    *,
    phase: str,
    with_hml_smoke: bool,
    base_url: str,
    allow_no_e2e: bool,
) -> dict:
    py_exec = _resolve_python()
    steps = _build_steps(phase, py_exec=py_exec, with_hml_smoke=with_hml_smoke, base_url=base_url)
    executed: list[dict] = []
    failures = 0
    skipped = 0

    for step in steps:
        missing_env = _missing_env(step.required_env)
        if missing_env:
            optional_skip = step.optional_if_env_missing or (allow_no_e2e and step.layer == "e2e")
            if optional_skip:
                skipped += 1
                executed.append(
                    {
                        "name": step.name,
                        "layer": step.layer,
                        "domains": list(step.domains),
                        "status": "skipped",
                        "reason": f"missing_env:{','.join(missing_env)}",
                        "command": step.command,
                    }
                )
                continue
            failures += 1
            executed.append(
                {
                    "name": step.name,
                    "layer": step.layer,
                    "domains": list(step.domains),
                    "status": "failed",
                    "reason": f"missing_env:{','.join(missing_env)}",
                    "command": step.command,
                }
            )
            continue

        ok, output = _run_capture(step.command)
        executed.append(
            {
                "name": step.name,
                "layer": step.layer,
                "domains": list(step.domains),
                "status": "passed" if ok else "failed",
                "command": step.command,
                "output": output,
            }
        )
        if not ok:
            failures += 1

    domains_covered = sorted({domain for step in steps for domain in step.domains})
    return {
        "phase": phase,
        "python": py_exec,
        "failures": failures,
        "skipped": skipped,
        "total_steps": len(steps),
        "domains_covered": domains_covered,
        "steps": executed,
        "ok": failures == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Executa matriz de regressão anti-regressão por domínio.")
    parser.add_argument(
        "--phase",
        choices=("pr", "homolog", "pre-release", "post-cutover"),
        default="pr",
        help="Fase-alvo do rollout.",
    )
    parser.add_argument("--with-hml-smoke", action="store_true", help="Inclui smoke operacional de HML na fase homolog.")
    parser.add_argument("--base-url", default="", help="URL para smoke HTTP em pós-cutover.")
    parser.add_argument(
        "--allow-no-e2e",
        action="store_true",
        help="Permite pular etapa e2e quando variáveis obrigatórias não estiverem disponíveis.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Imprime resultado em JSON.")
    args = parser.parse_args()

    result = run_phase(
        phase=args.phase,
        with_hml_smoke=bool(args.with_hml_smoke),
        base_url=(args.base_url or "").strip(),
        allow_no_e2e=bool(args.allow_no_e2e),
    )

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== Domain Regression Matrix ===")
        print(f"Fase: {result['phase']}")
        print(f"Python: {result['python']}")
        print(f"Cobertura de domínios: {', '.join(result['domains_covered'])}")
        print(f"Passos: {result['total_steps']} | Falhas: {result['failures']} | Skips: {result['skipped']}")
        for step in result["steps"]:
            print(f"- [{step['status']}] {step['name']} ({step['layer']})")
            if step.get("reason"):
                print(f"  motivo: {step['reason']}")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
