"""Verifica a configuração sem gastar: geocodifica a loja e manda requisições VALIDATE_ONLY.

Uso:  .\\.venv\\Scripts\\python.exe scripts\\check_setup.py

- Confere .env, chave de Geocoding e credenciais ADC.
- Testa se DRIVING e TWO_WHEELER são aceitos (VALIDATE_ONLY não é cobrado).
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.geocoding import Geocoder  # noqa: E402
from app.models import Courier, LatLng, Problem, Stop  # noqa: E402
from app.optimizer.google import GoogleRouteOptimizer  # noqa: E402
from app.usage import UsageLog  # noqa: E402


def main() -> int:
    s = get_settings()
    print(f"Projeto GCP: {s.google_cloud_project or '(vazio!)'}")
    print(f"Loja: {s.store_address or '(vazio!)'}")

    geo = Geocoder(s.geocoding_api_key, s.data_dir / "geocache.json",
                   region=s.geocode_region, components=s.geocode_components)
    store = geo.geocode(s.store_address)
    if not store:
        print("ERRO: loja não encontrada pela Geocoding API")
        return 1
    print(f"Geocoding OK: {store.formatted_address} ({store.location.as_str()}) [{store.location_type}]")

    depot = Stop(id="loja", address=store.formatted_address, location=store.location)
    near = Stop(id="t1", address="teste", location=LatLng(lat=store.location.lat + 0.01, lng=store.location.lng),
                order_id="teste", package="M", volume_l=2)
    dep = datetime.now(ZoneInfo(s.timezone)) + timedelta(hours=1)
    usage = UsageLog(s.data_dir / "usage.jsonl", s.timezone, s.monthly_shipment_cap)
    opt = GoogleRouteOptimizer(s.google_cloud_project, usage, solving_mode="VALIDATE_ONLY")

    ok = True
    for mode in ("DRIVING", "TWO_WHEELER"):
        p = Problem(depot=depot, stops=[near], departure=dep, deadline_minutes=60,
                    couriers=[Courier(name="teste", capacity_l=40, slack=s.capacity_slack)],
                    reserves=[Courier(name="extra", capacity_l=40, slack=s.capacity_slack)], travel_mode=mode)
        try:
            sol = opt.optimize(p)
            errs = "; ".join(sol.validation_errors)
            print(f"{mode}: {'OK' if not errs else 'ERROS: ' + errs}")
        except Exception as e:  # noqa: BLE001
            ok = ok and mode != "DRIVING"
            print(f"{mode}: FALHOU — {e}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
