from hermes.domain.logs import summarize_log


def test_dagger_internal_ids_are_dropped_from_the_summary() -> None:
    noisy = (
        "failed to load container from converted ID: load Container@"
        + "Q3BzMkNoVjRlR2d6T2pRMVpHWTNZelV4TXpVMk5qSmlOakVTcEFFS0ZYaDRhRE02TVRZ" * 3
        + ": load xxh3:45df7c5135662b61: inputs: load xxh3:6724e109db49903a: inputs: "
        "failed to content hash dockerfile copy: lstat /saida: no such file or directory"
    )
    summary = summarize_log(noisy)
    assert (
        summary == "failed to content hash dockerfile copy: lstat /saida: no such file or directory"
    )


def test_regular_logs_are_kept() -> None:
    assert summarize_log("step 1\nerror: x\nstep 2") == "error: x\nstep 1\nstep 2"
