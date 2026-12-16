"""Checks a payload against the fields `rules.job_status` defines: none
missing, none it does not name."""

from sand.rules.job_status import ReadyEdit, Report, Result, Status, WrittenRow


def check_fields(payload: dict, shape: type) -> None:
    unknown = payload.keys() - shape.__annotations__.keys()
    assert not unknown, f'not a field of {shape.__name__}: {sorted(unknown)}'
    missing = shape.__required_keys__ - payload.keys()
    assert not missing, f'missing in {shape.__name__}: {sorted(missing)}'


def check_report(report: dict) -> None:
    check_fields(report, Report)
    for edit in report['ready']:
        check_fields(edit, ReadyEdit)


def check_status(status: dict) -> None:
    check_fields(status, Status)
    for report in status['inputs']:
        check_report(report)
    if status['phase'] == 'completed':
        assert Result.__annotations__.keys() <= status.keys()
        for row in status['written']:
            check_fields(row, WrittenRow)
