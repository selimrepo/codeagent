from codeagent.autonomous_workspace import _failure_signatures


def test_failure_signatures_extract_pytest_node_ids():
    output = """=========================== short test summary info ============================
FAILED tests/test_api.py::test_create - AssertionError: bad response
ERROR tests/test_db.py::test_connection - setup failed
"""
    assert _failure_signatures(output) == {
        "tests/test_api.py::test_create",
        "tests/test_db.py::test_connection",
    }


def test_failure_signatures_supports_unittest_style_lines():
    assert _failure_signatures("FAIL: test_payment (tests.test_billing.BillingTests)") == {
        "test_payment (tests.test_billing.BillingTests)"
    }


def test_failure_signatures_do_not_invent_test_ids():
    assert _failure_signatures("container failed to start") == set()
