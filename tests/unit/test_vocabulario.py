"""Termos oficiais (VOC-01): o que o dev lê no PR e no portal não usa as variantes proibidas.

Os padrões são os ``proibidos`` do ``tools/termos.json`` da documentação.
"""

import re

from hermes.domain.gate_jobs import GATE_LABEL
from hermes.domain.rule_titles import RULE_TITLE

PROHIBITED = re.compile(
    r"\bpós-morte\b|\bisenç(ão|ões)\b|\bwaves?\b|\btrilhas?\b|\balvos?\b"
    r"|o autor não conta|nunca o autor|que não seja o autor",
    re.IGNORECASE,
)


def test_rule_titles_and_gate_labels_use_official_terms() -> None:
    texts = [*RULE_TITLE.values(), *GATE_LABEL.values()]
    assert [t for t in texts if PROHIBITED.search(t)] == []
