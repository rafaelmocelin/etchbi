from backend.api.app import _etchbi_error_status_code
from backend.shared.errors import CustomerConnectionError


def test_customer_connection_error_is_service_unavailable() -> None:
    assert _etchbi_error_status_code(CustomerConnectionError("unavailable")) == 503
