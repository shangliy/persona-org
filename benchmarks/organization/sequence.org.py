project = Project("Make the README explain team collaboration and evolution", budget_usd=0, max_iterations=6)
lead = Person("lead", "planner")
author = Person("writer", "author", write=True)
critic = Person("outsider", "critic", blind=True, distinct_from=[author])
editor = Person("editor", "editor")
page = Slot("page", "README.md", write=[author], read=[critic, editor])

delivery = Sequence(name="delivery", steps=[
    lead.handoff(),
    Loop(max_rounds=2, stop_on=["APPROVE"], steps=[
        author.handoff(reads=["decisions"]),
        critic.blind_review(reads=[page]),
    ]),
    editor.handoff(reads=[page]),
])
