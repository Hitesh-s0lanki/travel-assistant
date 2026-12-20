import httpx
import pytest

from src.agents import RailwayAgent
from src.tools import railradar


@pytest.fixture
def mock_railradar(monkeypatch):
    monkeypatch.setenv("RAILRADAR_API_KEY", "test-key")
    def install(handler):
        monkeypatch.setattr(
            railradar,
            "AsyncClient",
            lambda **kwargs: httpx.AsyncClient(
                transport=httpx.MockTransport(handler), **kwargs
            ),
        )

    return install


def test_railradar_tools_are_enabled_only_when_configured(monkeypatch):
    monkeypatch.delenv("RAILRADAR_API_KEY", raising=False)
    assert railradar.search_direct_trains not in RailwayAgent().tools

    monkeypatch.setenv("RAILRADAR_API_KEY", "test-key")
    assert {
        railradar.search_direct_trains,
        railradar.get_train_fare,
        railradar.get_seat_availability_forecast,
    } <= set(RailwayAgent().tools)


@pytest.mark.asyncio
async def test_direct_train_search_uses_boarding_date_and_exact_stations(mock_railradar):
    def route(request):
        assert request.url.host == "api.railradar.in"
        assert request.url.path == "/v1/trains/between/BDTS/JU"
        assert request.url.params == httpx.QueryParams(
            {"date": "2026-12-09", "byCity": "false"}
        )
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(
            200, json={"success": True, "data": {"trains": [], "count": 0}}
        )

    mock_railradar(route)
    result = await railradar.search_direct_trains("bdts", "ju", "2026-12-09")

    assert result["status"] == "ok"
    assert result["matched_trains"] == 0
    assert result["trains"] == []


@pytest.mark.asyncio
async def test_reservation_data_is_specific_to_requested_date(mock_railradar):
    def reservation(request):
        assert request.url.params == httpx.QueryParams(
            {
                "source": "BDTS",
                "destination": "JU",
                "journeyDate": "2026-12-09",
                "classCode": "3A",
                "quotaCode": "GN",
            }
        )
        if request.url.path == "/v1/trains/01234/fare":
            data = {"breakdown": {"totalFare": "1447"}}
        else:
            assert request.url.path == "/v1/trains/01234/seats"
            data = {"calendar": [{"date": "2026-12-10", "statusCode": "AVAILABLE"}]}
        return httpx.Response(200, json={"success": True, "data": data})

    mock_railradar(reservation)
    selection = ("01234", "BDTS", "JU", "2026-12-09", "3A")
    fare = await railradar.get_train_fare(*selection)
    seats = await railradar.get_seat_availability_forecast(*selection)

    assert fare["fare"]["totalFare"] == "1447"
    assert fare["data_type"] == "fare_estimate"
    assert seats["status"] == "no_forecast_for_date"
    assert seats["forecast"] is None


@pytest.mark.asyncio
async def test_rate_limit_is_reported_separately_from_a_successful_empty_result(mock_railradar):
    mock_railradar(lambda _: httpx.Response(429))
    result = await railradar.search_direct_trains("BDTS", "JU", "2026-12-09")

    assert result["status"] == "provider_rate_limited"
    assert "trains" not in result


@pytest.mark.parametrize(
    ("tool", "endpoint", "status_code"),
    [
        (railradar.get_train_fare, "fare", 403),
        (railradar.get_seat_availability_forecast, "seats", 401),
    ],
)
@pytest.mark.asyncio
async def test_reservation_access_denial_returns_official_handoff(
    mock_railradar, tool, endpoint, status_code
):
    def denied(request):
        assert request.url.path == f"/v1/trains/01234/{endpoint}"
        return httpx.Response(status_code)

    mock_railradar(denied)
    result = await tool("01234", "BDTS", "JU", "2026-12-09", "3A")

    assert result == {
        "status": "provider_access_denied",
        "source": railradar.SOURCE,
        "official_service": {
            "name": "IRCTC train search",
            "url": "https://www.irctc.co.in/nget/train-search",
        },
    }
