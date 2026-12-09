from hermes.domain.reviewers import ReviewRequest, mention, mentions, review_request


def test_mentions_notify_people_and_teams() -> None:
    assert mention("lia") == "@lia"
    assert mention("acme*lideres") == "@acme/lideres"
    assert mentions(["lia", "acme*lideres"]) == "@lia, @acme/lideres"
    assert mentions([]) == "qualquer aprovador"


def test_review_request_splits_people_and_teams_of_the_org() -> None:
    request = review_request(["lia", "acme*lideres", "outra*time", "Dora", "lia"], "acme")
    assert request == ReviewRequest(("lia", "Dora"), ("lideres",))


def test_excluded_people_are_not_asked() -> None:
    request = review_request(["lia", "dora"], "acme", excluded=["DORA"])
    assert request.users == ("lia",)
    assert not review_request(["dora"], "acme", excluded=["dora"])
