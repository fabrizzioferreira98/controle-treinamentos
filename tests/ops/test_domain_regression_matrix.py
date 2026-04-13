from ops.scripts.qa.run_domain_regression_matrix import _build_steps


def _step_names(phase: str) -> set[str]:
    steps = _build_steps(
        phase,
        py_exec="python",
        with_hml_smoke=False,
        base_url="",
    )
    return {step.name for step in steps}


def test_pre_release_phase_contains_mandatory_cutover_steps():
    names = _step_names("pre-release")
    assert "domain_full_non_e2e" in names
    assert "domain_e2e_critical" in names
    assert "db_consistency_pre_release" in names
    assert "domain_backfill_pre_release_dry_run" in names


def test_all_phases_cover_domain_or_structural_risk():
    for phase in ("pr", "homolog", "pre-release", "post-cutover"):
        steps = _build_steps(
            phase,
            py_exec="python",
            with_hml_smoke=False,
            base_url="",
        )
        covered = {domain for step in steps for domain in step.domains}
        assert covered & {"M1", "M2", "M3", "M4", "M5"}
        assert covered & {"STRUCTURAL", "CUTOVER", "BACKFILL"}
