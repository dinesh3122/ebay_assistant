import pytest

from ebay_negotiation_agent.search.ebay_api import EbayApiError
from ebay_negotiation_agent.search.service import SearchService


class FakeEbay:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def get_item(self, item_id, *, postal_code):
        self.calls.append((item_id, postal_code))
        if self.error:
            raise self.error
        return self.result


def test_fresh_availability_check_reads_item_and_returns_available_status():
    ebay = FakeEbay({"itemId": "item-1", "estimatedAvailabilityStatus": "IN_STOCK"})
    service = SearchService(ebay)

    status = service.check_availability("item-1", postal_code="02139")

    assert status == "IN_STOCK"
    assert ebay.calls == [("item-1", "02139")]


def test_fresh_availability_check_treats_missing_status_as_unknown():
    service = SearchService(FakeEbay({"itemId": "item-1"}))

    assert service.check_availability("item-1", postal_code="02139") == "UNKNOWN"


def test_fresh_availability_check_treats_not_found_as_unavailable():
    service = SearchService(FakeEbay(error=EbayApiError("item ended", status_code=404)))

    assert service.check_availability("item-1", postal_code="02139") == "UNAVAILABLE"


def test_fresh_availability_check_propagates_transient_api_failures():
    service = SearchService(FakeEbay(error=EbayApiError("rate limited", status_code=429)))

    with pytest.raises(EbayApiError):
        service.check_availability("item-1", postal_code="02139")
