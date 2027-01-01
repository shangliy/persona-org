project = Project("Verify a README revision against the agreed goals", budget_usd=0, max_iterations=4)
author = Person("writer", "author", write=True)
reviewer = Person("reader", "critic", blind=True, distinct_from=[author])
page = Slot("page", "README.md", write=[author], read=[reviewer])

delivery = Sequence(name="delivery", human_gate=["APPROVE"], steps=[
    Loop(max_rounds=2, stop_on=["APPROVE"], steps=[
        author.handoff(reads=["decisions"]),
        reviewer.blind_review(reads=[page]),
    ]),
    Retrospect(),
])
