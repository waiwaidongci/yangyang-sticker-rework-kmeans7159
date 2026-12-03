"""Test environment: settings must exist before the app package is imported."""
import os

os.environ.setdefault("JWT_SECRET", "test-secret-test-secret-test-secret-0123")
os.environ.setdefault("SEED_DEMO", "false")
