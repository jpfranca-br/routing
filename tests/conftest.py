from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.models import Courier, LatLng, Problem, Stop

TZ = ZoneInfo("America/Sao_Paulo")


def stop(i: int, lat: float = -22.95, lng: float = -43.18) -> Stop:
    # volumes alternam M (2 L) e G (5 L)
    package, vol = ("G", 5.0) if i % 2 else ("M", 2.0)
    return Stop(id=f"s{i}", address=f"Rua {i}, Rio de Janeiro", location=LatLng(lat=lat + i * 0.001, lng=lng),
                order_id=f"10{i}", package=package, volume_l=vol)


@pytest.fixture
def problem() -> Problem:
    return Problem(
        depot=Stop(id="loja", address="Loja Biffy", location=LatLng(lat=-22.9519, lng=-43.1840)),
        stops=[stop(i) for i in range(5)],
        departure=datetime(2026, 12, 3, 10, 0, tzinfo=TZ),
        deadline_minutes=90,
        couriers=[
            Courier(id="a1", name="Ana", plate="ABC1D23", capacity_l=40, slack=0.85),
            Courier(id="j1", name="João", capacity_l=60, slack=0.85),
        ],
        reserves=[
            Courier(id="c1", name="Carla", capacity_l=60, slack=0.85),
            Courier(id="d1", name="Davi", plate="XYZ9K88", capacity_l=50, slack=0.9, whatsapp="5521977776666"),
        ],
        service_minutes=3,
        travel_mode="DRIVING",
        travel_duration_multiple=0.8,
    )
