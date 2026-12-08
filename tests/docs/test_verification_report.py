# SPDX-License-Identifier: Apache-2.0
"""The mock integration report is listed from the manual's /livingproof/ prefix."""
import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.verification_report


def test_verification_report_lists_the_integration_run(browser, server):
    context = browser.new_context()
    page = context.new_page()
    response = page.goto(f"{server}/verification-report/index.html", wait_until="networkidle")
    assert response is not None and response.ok
    expect(page.locator("#runs-list .run-button")).not_to_have_count(0)
    expect(page.locator("#runs-status")).not_to_have_text("No runs listed in index.json.")
    expect(page.locator("#run-detail")).to_contain_text("PASS")
    context.close()
