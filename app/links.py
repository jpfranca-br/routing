"""Links do Google Maps (Maps URLs) para o entregador abrir no celular.

Maps URLs aceitam um número limitado de waypoints; rotas maiores viram vários links em
sequência. O primeiro link sai da loja; os seguintes omitem `origin`, então o app usa a
localização atual do entregador.
"""

from urllib.parse import urlencode

from app.models import LatLng

BASE = "https://www.google.com/maps/dir/?"


def maps_links(
    origin: LatLng,
    points: list[LatLng],
    *,
    max_waypoints: int = 9,
    travel_mode: str = "driving",
) -> list[str]:
    if not points:
        return []
    per_link = max_waypoints + 1  # waypoints + destino
    links = []
    for i in range(0, len(points), per_link):
        chunk = points[i : i + per_link]
        params = {"api": "1"}
        if i == 0:
            params["origin"] = origin.as_str()
        params["destination"] = chunk[-1].as_str()
        if len(chunk) > 1:
            params["waypoints"] = "|".join(p.as_str() for p in chunk[:-1])
        params["travelmode"] = travel_mode
        links.append(BASE + urlencode(params, safe=",|"))
    return links


def travel_mode_for_links(mode: str) -> str:
    return {"WALKING": "walking", "TWO_WHEELER": "two-wheeler"}.get(mode, "driving")
