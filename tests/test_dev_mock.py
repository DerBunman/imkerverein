import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "payment_mock", Path(__file__).resolve().parents[1] / "devtools" / "payment_mock.py"
)


def test_mock_payment_is_deterministic_and_offline():
    # devtools is mounted only in development/test, not the production image.
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    result = module.simulate("demo-order", 1200)
    assert result == module.simulate("demo-order", 1200)
    assert result["provider"] == "mock"
    assert result["currency"] == "EUR"
    assert result["amount_cents"] == 1200
    assert module.simulate("demo-order", 1200, "failed")["status"] == "failed"
    with pytest.raises(ValueError):
        module.simulate("demo-order", 0)
