"""Where ``/me/ui-settings`` is mounted and how it is handled: synchronous handlers, an address that names no
user, a mutation classified as personal state and one mount under the v1 context."""
import inspect

from flowgate.account.settings.ui import routes as ui_settings_routes


def test_handlers_stay_synchronous():
    # The store below is synchronous; an async handler would block the loop for
    # every other request.
    assert not inspect.iscoroutinefunction(ui_settings_routes.get_my_ui_settings)
    assert not inspect.iscoroutinefunction(ui_settings_routes.patch_my_ui_settings)


def test_the_address_names_no_user():
    paths = {route.path for route in ui_settings_routes.router.routes}
    assert paths == {"/me/ui-settings"}


def test_the_patch_is_classified_as_personal_state():
    # Otherwise the group/project gate would judge a per-user preference, and the mutation
    # inventory guard would have to invent a group for a URL that names none.
    from flowgate.workspace.document.core import mutation_policy as policy

    resource, reason = policy.classify_mutation_route(
        "/flowgate/api/v1/me/ui-settings", {"PATCH"}
    )
    assert (resource, reason) == ("personal", "per_user_state")


def test_the_router_is_mounted_under_the_v1_context(app):
    paths = {route.path for route in app.routes if getattr(route, "path", "").endswith("ui-settings")}
    assert paths == {"/flowgate/api/v1/me/ui-settings"}
