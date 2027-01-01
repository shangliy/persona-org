"""Cross-domain tasks where the subject and the requested work differ."""
import pytest
from persona_org.project import infer_template_for_goal
from persona_org.team_builder import _infer_domain_roles


@pytest.mark.parametrize("goal,template", [
    ("给论文排版器修复崩溃，交付补丁和回归测试。", "software-dev"),
    ("Deliver a pull request for the GTM metrics collector.", "software-dev"),
    ("复验文献中的结论，只交实验记录。", "auto-research"),
    ("Replicate the paper's ablation using fixed budgets.", "auto-research"),
    ("为论文助手设计开发者触达方案。", "gtm-brand"),
    ("Prepare an outreach plan for our research paper assistant.", "gtm-brand"),
    ("Revise the manuscript on go-to-market experiments.", "paper-iteration"),
    ("优化 AutoResearch 的 README，说明如何运行实验。", "software-dev"),
    ("Review the paper on automated research.", "paper-iteration"),
    ("Fix the README typo in the manuscript repo.", "software-dev"),
])
def test_delivery_intent(goal, template):
    inferred, domain = infer_template_for_goal(goal)
    assert inferred == template
    assert _infer_domain_roles(goal)[0] == domain


def test_explicit_domain_wins():
    assert infer_template_for_goal("Deliver a pull request", "paper")[0] == "paper-iteration"
