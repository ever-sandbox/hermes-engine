from datetime import date

from hermes.domain.dev_mode import dev_mode_status
from hermes.domain.promotion import overlay_path
from hermes.services.approvals import production_findings
from tests.unit.test_promotion import CONFIG, FakePRs

TODAY = date(2026, 11, 28)


def test_dev_mode_window() -> None:
    assert dev_mode_status(None, TODAY) == (False, ())
    active, findings = dev_mode_status(date(2026, 12, 31), TODAY)
    assert active
    assert [f.rule_id for f in findings] == ["DEV001"]
    assert dev_mode_status(date(2026, 11, 1), TODAY)[1][0].rule_id == "DEV002"
    assert dev_mode_status(date(2027, 6, 1), TODAY)[1][0].rule_id == "DEV003"
    assert not dev_mode_status(date(2027, 6, 1), TODAY)[0]


class LabeledPRs(FakePRs):
    def __init__(self, labelers: list[str]) -> None:
        super().__init__()
        self.labelers = labelers

    def current_labelers(self, number: int, label: str) -> list[str]:
        return self.labelers


PROD = [overlay_path("apps-api", "prod")]


def test_author_label_only_counts_in_dev_mode() -> None:
    # CONFIG exige aprovador "ana"; o autor do PR é "bot".
    assert production_findings(LabeledPRs(["bot"]), CONFIG, 6, PROD, dev_mode=False)  # type: ignore[arg-type]
    assert production_findings(LabeledPRs(["bot"]), CONFIG, 6, PROD, dev_mode=True) == []  # type: ignore[arg-type]


def test_label_by_stranger_never_counts() -> None:
    assert production_findings(LabeledPRs(["caio"]), CONFIG, 6, PROD, dev_mode=True)  # type: ignore[arg-type]
