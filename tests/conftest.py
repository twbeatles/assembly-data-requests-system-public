# -*- coding: utf-8 -*-
"""Pytest session hooks for this repository.

Reporting only: never skips, selects, or fabricates results. The browser gate
(tests/test_dashboard_browser_gate.py) legitimately skips itself where
Chromium/Edge or Node is missing, but that skip is invisible in a plain run
and a green suite gets misread as "dashboard verified" (ISSUE-003). This hook
prints an explicit section so "passed" and "not inspected" stay distinct.
"""


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    try:
        skipped = terminalreporter.stats.get("skipped", [])
    except Exception:
        return
    gate_skips = [
        report
        for report in skipped
        if "browser_gate" in str(getattr(report, "nodeid", ""))
        and "dependencies_present_when_required"
        not in str(getattr(report, "nodeid", ""))
    ]
    if not gate_skips:
        return
    terminalreporter.section("BROWSER GATE", sep="=")
    terminalreporter.write_line(
        "BROWSER GATE SKIPPED: %d test(s) did not execute "
        "(Chromium/Edge or Node missing). "
        "Single-HTML verification was NOT performed." % len(gate_skips)
    )
    for report in gate_skips:
        longrepr = getattr(report, "longrepr", None)
        reason = (
            longrepr[2] if isinstance(longrepr, tuple) and len(longrepr) == 3 else ""
        )
        terminalreporter.write_line(
            "  SKIPPED %s%s"
            % (getattr(report, "nodeid", "?"), (" -- " + reason) if reason else "")
        )
    terminalreporter.write_line(
        "Set REQUIRE_BROWSER_GATE=1 to fail instead of skipping."
    )
