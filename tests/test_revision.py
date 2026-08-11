from chat_backend.models import RevisionRoute
from chat_backend.revision import classify_revision_request


def test_pressure_change_affects_requirements():
    assert classify_revision_request("reduce max pressure to 120 bar") == RevisionRoute.requirements_affecting


def test_component_change_is_topology_only():
    assert classify_revision_request("switch the holding valve to a pilot check valve") == RevisionRoute.topology_only


def test_explanation_is_presentation_only():
    assert classify_revision_request("explain why you selected these components") == RevisionRoute.presentation_only

