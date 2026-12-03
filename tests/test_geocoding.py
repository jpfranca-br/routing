from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.geocoding import Geocoder, GeocodingError, normalize


def _ok(lat=-22.95, lng=-43.18, location_type="ROOFTOP", partial=False):
    return {
        "status": "OK",
        "results": [
            {
                "formatted_address": "R. Voluntários da Pátria, 100 - Botafogo, Rio de Janeiro - RJ",
                "geometry": {"location": {"lat": lat, "lng": lng}, "location_type": location_type},
                "partial_match": partial,
            }
        ],
    }


def _geocoder(tmp_path, handler, **kw):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Geocoder("fake-key", tmp_path / "geo.json", client=client, **kw)


def test_geocode_and_cache(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.params["region"] == "br"
        assert request.url.params["components"] == "country:BR"
        return httpx.Response(200, json=_ok())

    g = _geocoder(tmp_path, handler, components="country:BR")
    r1 = g.geocode("Rua Voluntários da Pátria, 100")
    r2 = g.geocode("  rua voluntários   da pátria, 100 ")
    assert r1.location.lat == -22.95 and r2.location.lng == -43.18
    assert len(calls) == 1  # segunda veio do cache (endereço normalizado)

    # cache persiste em disco
    g2 = _geocoder(tmp_path, lambda r: pytest.fail("não deveria chamar a API"))
    assert g2.geocode("Rua Voluntários da Pátria, 100").formatted_address.startswith("R. Volunt")


def test_cache_expires(tmp_path):
    n = []
    g = _geocoder(tmp_path, lambda r: (n.append(1), httpx.Response(200, json=_ok()))[1], cache_days=30)
    g.geocode("x")
    key = normalize("x")
    g._cache[key]["cached_at"] = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    g.geocode("x")
    assert len(n) == 2


def test_zero_results_returns_none(tmp_path):
    g = _geocoder(tmp_path, lambda r: httpx.Response(200, json={"status": "ZERO_RESULTS", "results": []}))
    assert g.geocode("lugar nenhum") is None


def test_error_status_raises(tmp_path):
    g = _geocoder(
        tmp_path,
        lambda r: httpx.Response(200, json={"status": "REQUEST_DENIED", "error_message": "bad key"}),
    )
    with pytest.raises(GeocodingError, match="REQUEST_DENIED"):
        g.geocode("x")


def test_imprecise_flag(tmp_path):
    g = _geocoder(tmp_path, lambda r: httpx.Response(200, json=_ok(location_type="APPROXIMATE")))
    assert g.geocode("Botafogo").is_imprecise
