"""The proposal's core journeys, clicked through in a real browser (Chromium via Playwright).

Run: ``uv run pytest tests/e2e`` (add ``--headed`` to watch).
"""

import re

from playwright.sync_api import Page, expect


def test_search_finds_frames_from_a_description(page: Page):
    page.goto("/")
    box = page.get_by_label("Describe the frames you want")
    box.fill("round titanium for women under $300")
    box.press("Enter")
    expect(page).to_have_url(re.compile(r"/search\?q="))
    expect(page.get_by_role("link", name="View Oakley Sobriquet")).to_be_visible()
    # the parsed filters are shown and the cards explain why they match
    expect(page.locator("main")).to_contain_text("Round")


def test_catalogue_fit_filter(page: Page, site):
    page.goto("/frames")
    expect(page.get_by_role("heading", name="All frames")).to_be_visible()
    filters = page.get_by_role("complementary", name="Filters")
    fit = filters.locator("fieldset", has=page.locator("legend", has_text="Fit"))
    chosen = fit.locator("label.check").first.locator("span").first.inner_text()
    fit.get_by_role("checkbox").first.click()  # the page re-renders from the new URL
    expect(fit.get_by_role("checkbox").first).to_be_checked()
    expect(page).to_have_url(re.compile(r"fit="))
    expected = page.request.get(f"{site.url}/api/products", params={"fit": chosen}).json()["total"]
    expect(page.locator("main")).to_contain_text(f"{expected} frame")
    expect(page.get_by_role("button", name=f"Remove {chosen}")).to_be_visible()
    # clearing the chip brings everything back
    page.get_by_role("button", name=f"Remove {chosen}").click()
    expect(page).not_to_have_url(re.compile(r"fit="))


def test_product_page_details_and_insights(page: Page):
    page.goto("/frames/1")
    expect(page.get_by_role("heading", level=1)).to_contain_text("Holbrook")
    expect(page.locator("main")).to_contain_text("OX8156")
    expect(page.get_by_role("heading", name="What people say")).to_be_visible()
    expect(page.get_by_role("heading", name="Review insights")).to_be_visible()
    expect(page.locator(".insights")).to_contain_text("% positive")
    expect(page.locator(".byage")).to_contain_text("By age group")


def _log_in(page: Page, username: str = "demo", password: str = "demo"):
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Log in", exact=True).click()
    expect(page.locator(".nav")).to_contain_text(f"Hi, {username}")


def test_login_is_the_first_screen(page: Page, logged_out):
    page.goto("/frames/3")  # any address shows only the login screen
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()
    expect(page.get_by_role("link", name="Frames")).to_have_count(0)
    expect(page.get_by_text("Sign up")).to_have_count(0)  # no registration
    # a wrong login is refused
    page.get_by_label("Username").fill("nobody-here")
    page.get_by_label("Password").fill("wrong password")
    page.get_by_role("button", name="Log in", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("do not match")


def test_demo_login_opens_the_site_and_log_out_closes_it(page: Page, logged_out):
    page.goto("/frames/3")
    _log_in(page)
    expect(page).to_have_url(re.compile(r"/frames/3$"))  # the address asked for
    expect(page.get_by_role("heading", level=1)).to_contain_text("Gregory Peck")
    page.get_by_role("button", name="Log out").click()
    expect(page.get_by_role("heading", name="Log in")).to_be_visible()


def test_post_structured_review_with_age_group_and_slider(page: Page):
    page.goto("/frames/3")
    form = page.locator("form#write-review")
    expect(form).to_contain_text("Posting as demo")
    form.get_by_role("radio", name="Overall: 5 of 5").click()
    form.get_by_role("radio", name="Comfort: 4 of 5").click()
    # posting without an age group is refused in the page
    form.get_by_role("button", name="Post review").click()
    age = form.get_by_label("Your age group")
    assert age.evaluate("el => !el.validity.valid")  # the browser stops the post
    expect(page.locator("article.rv").first).not_to_contain_text("Featherweight")
    form.get_by_label("Your age group").select_option("30-40")
    slider = form.get_by_role("slider")
    slider.focus()
    slider.press("End")  # all the way: "older"
    expect(form.locator(".agefx-ends .on")).to_have_text("older")
    form.get_by_label("Review").fill("Featherweight and the zebrawood temples are gorgeous.")
    form.get_by_role("button", name="Post review").click()
    expect(form.get_by_role("status")).to_contain_text("Thanks")
    first = page.locator("article.rv").first
    expect(first).to_contain_text("demo")
    expect(first).to_contain_text("aged 30–40")
    expect(first).to_contain_text("Looks older")


def test_favourites_hold_five(page: Page):
    page.goto("/frames")
    saves = page.get_by_role("button", name=re.compile(r"^Save "))
    expect(saves.first).to_be_visible()
    assert saves.count() >= 6
    saved = page.get_by_role("button", name=re.compile(r"^Remove .* from saved"))
    for i in range(5):
        page.get_by_role("button", name=re.compile(r"^Save ")).first.click()
        expect(saved).to_have_count(i + 1)
    expect(page.get_by_role("button", name=re.compile(r"^Remove .* from saved"))).to_have_count(5)
    page.get_by_role("button", name=re.compile(r"^Save ")).first.click()  # a sixth
    expect(page.get_by_role("alert")).to_contain_text("5")
    expect(page.get_by_role("button", name=re.compile(r"^Remove .* from saved"))).to_have_count(5)
    page.goto("/saved")
    expect(page.get_by_role("heading", name="Saved frames")).to_be_visible()
    expect(page.get_by_role("button", name="Compare all 5")).to_be_visible()


def test_price_check_with_mocked_claude(page: Page, site):
    page.goto("/frames/1")
    page.get_by_role("button", name=re.compile(r"^Save ")).first.click()
    page.goto("/saved")
    before = site.prices.calls
    page.get_by_role("button", name="Price check").click()
    table = page.locator("table.pctable")
    expect(table).to_be_visible(timeout=30_000)
    for shop in ("Yateem Optician", "Magrabi", "Dubai Optical"):
        expect(table.get_by_role("columnheader", name=shop)).to_be_visible()
    expect(table).to_contain_text("690")  # the canned Dubai Optical price, in AED
    assert site.prices.calls > before


def test_compare_with_silhouette_overlay(page: Page):
    page.goto("/compare?ids=1,5,3")
    expect(page.get_by_role("heading", name="Front shape")).to_be_visible()
    svg = page.locator(".shapes svg")
    expect(svg.locator("g[fill]")).to_have_count(2)  # frames 1 and 5 have outlines, 3 has none
    expect(page.locator(".shapes")).to_contain_text("No outline for")
    expect(page.locator(".alike")).to_contain_text("%")
    # fading to the last frame dims the first
    slider = page.locator("#shape-fade")
    slider.focus()
    slider.press("End")
    opacities = svg.locator("g[fill]").evaluate_all("gs => gs.map(g => Number(g.style.opacity))")
    assert opacities[0] < 0.2 and opacities[-1] == 1
    # hiding one from the legend removes it
    page.locator(".shape-legend button").first.click()
    expect(svg.locator("g[fill]")).to_have_count(1)
    # the comparison table has the review rows
    expect(page.get_by_role("rowheader", name="Reviews positive")).to_be_visible()


def test_compare_from_catalogue_buttons(page: Page):
    page.goto("/frames")
    buttons = page.get_by_role("button", name="Compare", exact=True)
    buttons.nth(0).click()
    page.get_by_role("button", name="Compare", exact=True).nth(0).click()
    expect(page.get_by_role("button", name="In compare ✓")).to_have_count(2)
    page.goto("/compare")
    expect(page.get_by_role("heading", level=1)).to_contain_text("Compare")
    expect(page.locator(".cmp table th[scope=col]")).to_have_count(3)  # label column + 2 frames
