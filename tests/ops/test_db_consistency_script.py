from ops.scripts.database.run_db_consistency import DATA_CHECKS


def test_data_checks_have_unique_names():
    names = [check.name for check in DATA_CHECKS]
    assert len(names) == len(set(names))


def test_data_checks_cover_domain_modules():
    modules = {check.module for check in DATA_CHECKS}
    assert {"M1", "M2", "M3", "M4"}.issubset(modules)
