from ops.scripts.database.run_domain_backfill import BACKFILL_STEPS


def test_backfill_steps_cover_core_modules():
    modules = {step.module for step in BACKFILL_STEPS}
    assert {"M1", "M2", "M3", "M4"}.issubset(modules)


def test_backfill_steps_have_unique_names():
    names = [step.name for step in BACKFILL_STEPS]
    assert len(names) == len(set(names))


def test_backfill_classification_values_are_canonical():
    allowed = {"additive", "backfill", "constraint", "cutover", "cleanup"}
    for step in BACKFILL_STEPS:
        assert step.classification in allowed
