# Roteirizador Biffy

## TL;DR

Roteirizador de entregas do Biffy (açougue online, RJ). Você cola os endereços do dia e informa o
prazo, quantos entregadores tem e a hora de saída. Ele devolve a rota de cada entregador com horário
estimado, um mapa e um link do Google Maps para o celular. Também avisa **"chame mais K
entregadores"** e lista os **endereços inviáveis** no prazo. Usa a Google Route Optimization API.

```powershell
git clone https://github.com/jpfranca-br/routing.git; cd routing
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
copy .env.example .env      # preencha projeto GCP, chaves e endereço da loja
gcloud auth application-default login
.\.venv\Scripts\python.exe scripts\check_setup.py     # verificação grátis (VALIDATE_ONLY)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Abra <http://localhost:8000>. Cole as entregas, uma por linha no formato `endereço ; tipo`
(ex.: `Rua X, 10 - Botafogo ; 2M+P`), informe a caçamba de cada entregador em litros
(`40, 40, 60` ou `João 40, Ana 60`) e clique em **Roteirizar**.
Para gerar rotas de verdade, mude `SOLVING_MODE=DEFAULT_SOLVE` no `.env` (**chamada cobrada**,
veja [Custos](#custos)).

---

## Configuração do Google Cloud (uma vez)

Pré-requisitos: [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`winget install Google.CloudSDK`)
e um projeto com faturamento ativo.

```powershell
gcloud auth login
gcloud config set project SEU_PROJECT_ID
gcloud services enable routeoptimization.googleapis.com geocoding-backend.googleapis.com maps-backend.googleapis.com apikeys.googleapis.com
gcloud auth application-default login
gcloud auth application-default set-quota-project SEU_PROJECT_ID
```

Duas chaves de API, cada uma com só o que precisa:

```powershell
# servidor: só Geocoding (vai em GEOCODING_API_KEY)
gcloud services api-keys create --display-name="biffy-geocoding-server" --api-target=service=geocoding-backend.googleapis.com
# navegador: só Maps JS e só a partir de localhost (vai em MAPS_JS_API_KEY)
gcloud services api-keys create --display-name="biffy-maps-browser" --api-target=service=maps-backend.googleapis.com --allowed-referrers="http://localhost:8000/*"
```

A Route Optimization API não usa chave: ela autentica pelas Application Default Credentials (ADC).

## Como funciona

| Conceito | Como é modelado no `optimizeTours` |
|---|---|
| Entrega | 1 shipment com 1 delivery: local, 3 min no cliente, `timeWindows.endTime = saída + prazo` |
| Entregador | veículo saindo da loja, sem `endLocation` (termina na última entrega; `RETURN_TO_STORE=true` muda isso) |
| Reforço | M veículos extras (padrão M = N) com `fixedCost` altíssimo: só são usados se necessário. Reservas usados = **"chame mais K"** |
| Inviável | `penaltyCost` alto em cada entrega; o que volta em `skippedShipments` não cabe no prazo nem com reforço |
| Cubagem | cada pedido tem tipos (`ORDER_TYPES`, padrão `P=1,M=2,G=5` litros) → `loadDemands`. Cada entregador tem sua caçamba → `loadLimits = caçamba × CAPACITY_SLACK` (padrão 85%, ajustável na tela) |
| Caçamba do reforço | `RESERVE_CAPACITY_L`; vazio = maior caçamba da equipe |
| Moto | `TRAVEL_MODE=DRIVING` + `TRAVEL_DURATION_MULTIPLE` (ex.: 0.8). `TWO_WHEELER` existe na API; `check_setup.py` testa se é aceito |
| Trânsito | `considerRoadTraffic: true` |

Custos relativos: pular entrega (10⁷) > chamar reforço (10⁵) > tempo de rota. Por isso o
otimizador prefere chamar reforço a deixar alguém sem entrega.

A cubagem é só uma soma de litros: o otimizador não sabe se as caixas encaixam fisicamente na
caçamba, e é por isso que existe a folga. Cada entregador faz uma única saída. Se a caçamba
estoura, o sistema pede reforço em vez de mandar alguém voltar à loja.

Linhas sem tipo ou com tipo inválido são ignoradas e listadas na tela. Endereços não encontrados ficam de fora e aparecem na tela. Os de localização aproximada (bairro,
rua sem número) também aparecem, para conferir.

### Arquitetura

```
app/
  models.py          Problem / Solution (independentes do Google)
  optimizer/base.py  interface Optimizer  ← troque por VROOM criando outra implementação
  optimizer/google.py  Google Route Optimization (único módulo que importa a lib do Google)
  orders.py          parser das linhas "endereço ; 2M+P" e das caçambas "João 40, Ana 60"
  geocoding.py       Geocoding API + cache em data/geocache.json (30 dias, conforme termos do Google)
  usage.py           contador de shipments em data/usage.jsonl + teto mensal
  links.py           links do Google Maps (divide rotas longas em partes)
  service.py         orquestra geocodificação → otimização → links
  main.py            FastAPI: GET /, GET /api/config, GET /api/usage, POST /api/plan
  static/            frontend (HTML + JS + Google Maps JavaScript API)
```

## Custos

- **Route Optimization (Fleet Routing):** cobra por shipment em toda chamada com mais de 1 veículo.
  São US$ 30 por 1.000, com 1.000 grátis por mês. Um dia com 100 entregas ≈ 100 shipments ≈ US$ 3
  depois da faixa grátis.
- `SOLVING_MODE=VALIDATE_ONLY` (padrão) **não é cobrado**, mas só valida e não gera rotas.
- Toda chamada fica registrada em `data/usage.jsonl`. O total aparece no topo da página e em `/api/usage`.
- `MONTHLY_SHIPMENT_CAP` (padrão 1000) **recusa** chamadas que passariam do teto do mês.
- Resultados `DEFAULT_SOLVE` ficam em cache (`data/optcache/`). Repetir a mesma entrada não gera
  nova cobrança.
- A Geocoding API também cobra, mas com cache cada endereço é pago só uma vez a cada 30 dias.

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes usam respostas mockadas e **nunca** chamam as APIs reais.

## Segurança

`.env`, credenciais e `data/` estão no `.gitignore`. Nunca commite chaves.
