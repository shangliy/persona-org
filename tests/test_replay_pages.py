"""Guard the standalone replay and the approval example on the published tour."""
from pathlib import Path

import pytest

from persona_org.replay import build_benchmark_replay_scenario, render_replay_html

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://shangliy.github.io/persona-org/"


def test_tour_and_standalone_replay_share_navigation():
    replay = render_replay_html()
    assert "__PORG_" not in replay
    assert replay.count("url(data:image/webp;base64,") == 2
    assert "url(data:font/woff;base64," in replay
    for filename in ("harbor.woff", "crew.webp", "workbench.webp"):
        assert f"url({filename})" not in replay
    assert replay.count("const REPLAY_DATA = ") == 1
    assert '<link rel="stylesheet"' not in replay and "<script src" not in replay
    for html in [replay, (ROOT / "docs/intro.html").read_text(encoding="utf-8")]:
        assert f'href="{SITE}"' in html and f'href="{SITE}intro/"' in html


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except api.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Optional Chromium not installed")
            raise
        yield chromium
        chromium.close()


@pytest.mark.parametrize("width,height", [(390, 844), (1440, 900)])
def test_demo_controls_and_outcomes_share_the_viewport(browser, width, height):
    page = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
    errors = []
    page.on("requestfailed", lambda request: errors.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))

    def in_view(selector):
        rect = page.locator(selector).bounding_box()
        assert rect and 0 <= rect["y"] <= height - rect["height"], (selector, rect)
        assert page.evaluate("document.documentElement.scrollWidth") <= width

    try:
        page.set_content(render_replay_html())
        page.evaluate("document.fonts.ready")
        assert page.evaluate("document.fonts.check('24px Harbor')")
        assert page.locator(".hero").evaluate(
            "el => getComputedStyle(el, '::before').backgroundImage.includes('data:image/webp')"
        )
        page.locator("summary").click()
        assert "faulty approvals" in page.inner_text("#metricsRow").lower()
        page.locator("summary").click()
        for scenario, count in enumerate([5, 2, 2]):
            page.select_option("#scenarioSelect", index=scenario)
            for step in range(1, count):
                previous = page.inner_text("#rightBadge")
                page.click("#nextBtn")
                assert page.inner_text("#rightBadge") != previous
                assert page.input_value("#scrubber") == str(step)
                in_view("#nextBtn")
                in_view("#rightBadge")
            assert page.is_disabled("#nextBtn")
            page.click("#prevBtn")
            assert page.input_value("#scrubber") == str(count - 2)

        benchmark = build_benchmark_replay_scenario({"n_tasks": 60})
        page.goto("about:blank")
        page.set_content(render_replay_html(extra_scenarios=[benchmark]))
        page.locator("summary").click()
        assert "Statistic: McNemar" in page.inner_text("#metricsRow")

        page.goto((ROOT / "docs/intro.html").as_uri())
        assert page.locator('input[value="pending"]').is_checked()
        assert page.locator(".hero").evaluate(
            "el => getComputedStyle(el, '::before').backgroundImage.includes('observatory.webp')"
        )
        for task, status, included in [
            (0, "pending", False), (0, "approved", True), (1, "approved", False),
            (2, "approved", False), (0, "withdrawn", False),
        ]:
            page.select_option("select", index=task)
            control = f'input[value="{status}"]'
            page.check(control)
            assert page.locator(control).is_checked()
            assert page.locator(control + " + span").evaluate(
                "label => getComputedStyle(label).backgroundColor === 'rgba(0, 0, 0, 0)'"
            )
            in_view(control)
            in_view("output")
            assert ("README skipped the install step." in page.inner_text("output")) is included
        assert not errors
    finally:
        page.close()
