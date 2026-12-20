"""Serve the real API with the pytest model for repeatable local load tests."""

from conftest import make_test_agent

import src.app as api

api.Orchestrator = make_test_agent
app = api.app
