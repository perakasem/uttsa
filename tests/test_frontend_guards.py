"""Source-level guards on the frontend.

These live in pytest so they run with everything else, and because the properties they
defend are architectural, not stylistic: `supabase-js` is for auth only, and the routing
decision exists in exactly one file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WEB_SRC = Path(__file__).resolve().parent.parent / "web" / "src"

# PostgREST entry points. Any of these in the browser bypasses FastAPI — and with it every
# authorization rule in the PRD.
POSTGREST_CALLS = re.compile(r"\b(?:supabase|client)\s*\.\s*(?:from|rpc|schema)\s*\(")

# The route guard reads these. Anything else branching on them is a second source of truth.
ROUTING_FIELDS = re.compile(r"\b(?:application_status|member_status)\b")
ROUTING_OWNERS = {"routing/RouteGuard.tsx", "api/client.ts"}


def _sources() -> list[Path]:
    if not WEB_SRC.exists():
        pytest.skip("web/ not present")
    return sorted(p for p in WEB_SRC.rglob("*.ts*") if p.is_file())


class TestSupabaseIsAuthOnly:
    def test_no_postgrest_calls_anywhere(self) -> None:
        offenders = [
            f"{path.relative_to(WEB_SRC)}:{index + 1}"
            for path in _sources()
            for index, line in enumerate(path.read_text().splitlines())
            if POSTGREST_CALLS.search(line) and "POSTGREST_CALLS" not in line
        ]
        assert offenders == [], (
            "the browser never talks to PostgREST — all data goes through FastAPI "
            f"(PRD §16). Found: {offenders}"
        )

    def test_only_one_module_constructs_the_client(self) -> None:
        creators = [
            str(path.relative_to(WEB_SRC))
            for path in _sources()
            if "createClient(" in path.read_text()
        ]
        assert creators == ["auth/client.ts"], f"one client, one file: {creators}"


class TestRoutingDecisionIsNotScattered:
    def test_only_the_guard_branches_on_routing_state(self) -> None:
        offenders = [
            str(path.relative_to(WEB_SRC))
            for path in _sources()
            if ROUTING_FIELDS.search(path.read_text())
            and str(path.relative_to(WEB_SRC)) not in ROUTING_OWNERS
        ]
        assert offenders == [], (
            "GET /me is read in one place and routed on in one place (F-APP-09). "
            f"Add a case to RouteGuard instead of branching in: {offenders}"
        )

    def test_the_guard_covers_every_application_state(self) -> None:
        guard = (WEB_SRC / "routing" / "RouteGuard.tsx").read_text()
        for state in ("null", "pending", "rejected"):
            assert state in guard, f"the guard does not handle application_status {state}"
        for destination in ("/apply", "/status", "/portal", "/exec/applications"):
            assert destination in guard, f"the guard never routes to {destination}"

    def test_privileged_roles_are_not_routed_to_the_application_form(self) -> None:
        # An exec/finance/admin is provisioned by RoleInvite, so `application_status` is
        # null and always will be — the same fact F-AUTH-13 makes the purge special-case.
        # Routing on that null alone sends the exec team to /apply forever.
        guard = (WEB_SRC / "routing" / "RouteGuard.tsx").read_text()
        for role in ("exec", "finance_officer", "admin"):
            assert f'"{role}"' in guard, f"the guard does not recognise {role} as privileged"
        assert "/exec/applications" in guard

    def test_every_routed_destination_has_a_page(self) -> None:
        app = (WEB_SRC / "App.tsx").read_text()
        for destination in (
            "/apply",
            "/status",
            "/portal/*",
            "/exec/applications",
            "/events",
            "/exec/events",
            "/exec/discount-codes",
        ):
            assert f'path="{destination}"' in app, f"App.tsx never mounts {destination}"

    def test_the_guard_permits_the_areas_beyond_the_home_destination(self) -> None:
        # An exec lands on /exec/applications. Without these, walking to /exec/events
        # bounces them straight back — the guard is the only thing that decides, so the
        # areas have to be named here rather than worked around in a page.
        guard = (WEB_SRC / "routing" / "RouteGuard.tsx").read_text()
        for area in ("/exec", "/admin", "/events"):
            assert f'"{area}"' in guard, f"the guard permits no route under {area}"


class TestStylesExistForTheClassesUsed:
    """A className referring to a rule nobody wrote fails silently.

    eslint and tsc both pass on `className="visually-hidden"` with no such rule anywhere,
    and the failure mode is not a blank style — it is screen-reader-only text rendering
    visibly in the middle of a table. Nothing else in the toolchain looks at this.
    """

    def test_every_class_name_used_is_defined(self) -> None:
        stylesheet = (WEB_SRC / "styles.css").read_text()
        used = {
            name
            for path in _sources()
            for match in re.finditer(r'className="([^"{}]+)"', path.read_text())
            for name in match.group(1).split()
        }
        missing = sorted(name for name in used if f".{name}" not in stylesheet)
        assert missing == [], f"className with no rule in styles.css: {missing}"


class TestClientStorageStaysMinimal:
    def test_no_ad_hoc_local_storage(self) -> None:
        # Persistent client storage is limited to supabase-js's own session store, the
        # scanner's IndexedDB queue (chunk 7), and optionally the pre-submit form.
        offenders = [
            f"{path.relative_to(WEB_SRC)}:{index + 1}"
            for path in _sources()
            for index, line in enumerate(path.read_text().splitlines())
            if "localStorage" in line or "indexedDB" in line
        ]
        assert offenders == [], f"unexpected client-side persistence: {offenders}"
