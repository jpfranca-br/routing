# CLAUDE.md — Roteirizador Biffy

Roteirizador de entregas para o Biffy (açougue online, Rio de Janeiro), ~100 entregas/dia.
Dono do repo: jpfranca-br/routing. Desenvolvimento em Windows (PowerShell), Python 3.13 em `.venv`.

## O que o MVP faz
Entrada: endereços, prazo máximo (min a partir da saída da loja), nº de entregadores, horário de
saída, endereço da loja. Saída: rota por entregador (ordem + ETA), mapa, link do Google Maps por
entregador, "chame mais K entregadores" e lista de endereços inviáveis no prazo.

## Modelagem (Google Route Optimization API, `optimizeTours`)
- Endereço → 1 shipment com 1 delivery: `arrivalLocation`, `duration` (SERVICE_MINUTES, padrão 3),
  `timeWindows.endTime = saída + prazo`, `penaltyCost` alto (sem ele o shipment vira obrigatório).
- Veículos: N reais (`fixedCost` ~0) + M reservas (`fixedCost` muito alto, M = N por padrão).
  Reservas usados na solução = K entregadores a chamar. `skippedShipments` = inviáveis.
- Custos: penalty (1e7) > fixedCost reserva (1e5) > custo por hora → prefere chamar reforço a pular.
- Cubagem (só volume): pedido "endereço ; 2M+P" com tipos em ORDER_TYPES (litros) →
  `loadDemands.volume_ml`; cada entregador com sua caçamba → `loadLimits.volume_ml.maxLoad =
  caçamba × CAPACITY_SLACK` (padrão 85%). Reforço usa RESERVE_CAPACITY_L (vazio = maior caçamba).
  Uma viagem por entregador (sem volta à loja para recarregar).
- `startLocation` = loja; sem `endLocation` (RETURN_TO_STORE=true muda isso).
- `considerRoadTraffic: true`, `populatePolylines: true`.
- travelMode configurável (DRIVING + `travelDurationMultiple` p/ moto; TWO_WHEELER existe na lib,
  suporte no Brasil a confirmar com chamada real).
- Auth: Application Default Credentials (lib `google-maps-routeoptimization`).
- Geocoding API com chave em `.env`; cache em `data/geocache.json` com validade de 30 dias (ToS).

## Arquitetura
- `app/optimizer/base.py` — interface `Optimizer` (`optimize(Problem) -> Solution`). Nada fora de
  `app/optimizer/google.py` pode importar a lib do Google: trocar por VROOM = nova implementação.
- `app/models.py` — modelos de domínio (pydantic). `app/geocoding.py`, `app/usage.py`,
  `app/links.py`, `app/service.py` (orquestra), `app/main.py` (FastAPI + estáticos em `app/static`).
- Frontend: HTML+JS puro, mapa com Google Maps JavaScript API (não misturar com mapas de terceiros).

## Custos — cuidado
- Fleet Routing cobra por shipment em toda chamada com >1 veículo (US$30/1000; 1.000 grátis/mês).
- `SOLVING_MODE=VALIDATE_ONLY` é grátis mas não devolve rotas. Use-o por padrão em testes.
- Toda chamada é registrada em `data/usage.jsonl`; `MONTHLY_SHIPMENT_CAP` bloqueia acima do teto.
- Respostas DEFAULT_SOLVE ficam em cache (`data/optcache/`) por hash da requisição: não repetir chamadas.
- Testes automatizados NUNCA chamam a API real (respostas mockadas).

## Regras de trabalho
- Commits pequenos; perguntar antes de dar push.
- Nunca commitar `.env`, chaves ou credenciais.
- Comandos: `.\.venv\Scripts\python.exe -m pytest` / `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`
