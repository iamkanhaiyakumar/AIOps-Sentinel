"""Run against a disposable local test database only. Creates a workspace."""

import secrets

from playwright.sync_api import expect, sync_playwright


def credentials(page, name, password):
    page.locator("input[name=username]").fill(name)
    page.locator("input[name=password]").fill(password)


def run():
    password = secrets.token_urlsafe(20)
    suffix = secrets.token_hex(6)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        owner = browser.new_page()
        owner.goto("http://127.0.0.1:3000/overview")
        owner.get_by_text("Create a new workspace").click()
        credentials(owner, "owner" + suffix, password)
        owner.get_by_role("button", name="Create workspace").click()
        expect(owner.get_by_text("Workspace members")).to_be_visible(timeout=12000)
        credentials(owner, "guest" + suffix, password)
        owner.get_by_text("Add member").click()
        role = owner.get_by_label("Role for guest" + suffix)
        expect(role).to_have_value("viewer")
        guest = browser.new_page()
        guest.goto("http://127.0.0.1:3000/overview")
        credentials(guest, "guest" + suffix, password)
        guest.get_by_role("button", name="Sign in").click()
        expect(guest.locator("b", has_text="Payments").first).to_be_visible()
        buttons = guest.get_by_role("button", name="Simulate fault")
        expect(buttons).to_have_count(0)
        role.select_option("operator")
        expect(buttons).to_have_count(3, timeout=12000)
        buttons.first.click()
        guest.get_by_text("Restore service").click()
        # The dashboard refreshes every 5 seconds.
        expect(guest.get_by_text("Resolved")).to_be_visible(timeout=12000)
        role.select_option("viewer")
        expect(buttons).to_have_count(0, timeout=12000)
        guest.get_by_text("Sign out").click()
        expect(guest.get_by_role("button", name="Sign in")).to_be_visible()
        browser.close()
        print("Browser RBAC flow passed")


if __name__ == "__main__":
    run()
