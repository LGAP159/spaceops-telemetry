# SpaceOps Telemetry

**Pipeline de telemetria e detecção de anomalias para uma espaçonave simulada.**

O SpaceOps gera medições de subsistemas, injeta falhas controladas, persiste os dados e mostra como regras de detecção respondem a cada evento. Um painel web permite executar uma simulação e investigar leituras, componentes e alertas sem precisar chamar a API manualmente.

> Projeto de demonstração: os dados e limites são sintéticos. O sistema não controla uma espaçonave e não deve ser usado para decisões operacionais reais.

## Demonstração rápida

### Windows e VS Code, sem Docker

Requer Python 3.11 ou superior. Abra a pasta `spaceops-telemetry` no VS Code e execute no terminal:

```powershell
.\scripts\start-demo.cmd
```

Na primeira execução, o script cria o ambiente virtual `.venv` e instala as dependências. A aplicação usa SQLite local; Docker não é necessário.

- Painel: <http://localhost:8000>
- Documentação interativa da API: <http://localhost:8000/docs>
- Métricas Prometheus: <http://localhost:8000/metrics/prometheus>

No painel, selecione um cenário — por exemplo, **Superaquecimento** — e clique em **Iniciar simulação**. O gráfico, os alertas e o estado dos componentes são atualizados, e o painel apresenta métricas da execução.

Para parar o servidor, pressione `Ctrl+C` no terminal.

### PostgreSQL com Docker Compose

Para executar com PostgreSQL, inicie o Docker Desktop e, na pasta do projeto, rode:

```powershell
docker compose up --build
```

O painel e a API continuam nos mesmos endereços. O PostgreSQL armazena os dados em um volume persistente. Para encerrar os serviços, pressione `Ctrl+C`.

### Linux ou macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
uvicorn spaceops.api:app --app-dir src --reload
```

Sem `DATABASE_URL`, o projeto usa SQLite local.

## O que o projeto demonstra

- **Geração de telemetria:** temperatura, tensão, bateria, velocidade angular e sinal de comunicação com ruído reproduzível por semente.
- **Injeção de falhas:** superaquecimento, queda de tensão, sensor travado, perda de comunicação e degradação gradual, além de um cenário nominal.
- **Pipeline de ingestão:** validação com Pydantic, persistência com SQLAlchemy e consultas por período e subsistema.
- **Detecção explicável:** limites operacionais, desvio estatístico pela mediana e detecção de sensor travado.
- **Investigação:** painel com séries temporais, estado dos componentes, alertas e resultados de cada simulação.
- **Resiliência:** tratamento de leituras duplicadas, valores ausentes, timestamps atrasados e indisponibilidade do banco.
- **Observabilidade:** latência, erros, contadores de ingestão e alertas em JSON e no formato Prometheus.
- **Experimentos:** comparação offline entre limites, regras estatísticas e Isolation Forest.

## Arquitetura

```mermaid
flowchart LR
    Sim[Simulador rotulado] --> API[FastAPI: validação e ingestão]
    API --> Rules[Limites + MAD + sensor travado]
    API --> DB[(SQLite local ou PostgreSQL)]
    Rules --> Alerts[Histórico de alertas]
    DB --> Panel[Painel de missão]
    Alerts --> Panel
    API --> Metrics[Métricas JSON / Prometheus]
    Bench[Benchmark offline] --> Compare[Limites vs regras vs Isolation Forest]
```

O detector online usa as faixas ilustrativas em `src/spaceops/detection.py`. Também sinaliza uma métrica que repete o mesmo valor em cinco leituras consecutivas e desvios superiores a seis MADs quando há histórico suficiente. Alertas são agrupados enquanto ativos e resolvidos quando uma leitura válida indica recuperação.

Isolation Forest é experimental e roda apenas no benchmark offline. Ele é treinado com sequências nominais; não faz parte do caminho da API.

## Cenários e indicadores

| Cenário | Comportamento injetado |
| --- | --- |
| `normal` | Leituras nominais com ruído |
| `overheating` | Temperatura do computador de bordo aumenta |
| `voltage_drop` | Tensão da unidade de distribuição cai rapidamente |
| `sensor_stuck` | Temperatura do sensor permanece constante |
| `comm_loss` | Sinal do rádio cai abaixo da faixa operacional |
| `gradual_degradation` | Tensão se degrada progressivamente |

As simulações incluem rótulos conhecidos, pois o próprio gerador injeta a falha. A resposta de `POST /simulator/run` apresenta matriz de confusão, precisão, recall, F1, taxa de falsos alarmes e latência até a primeira detecção de uma amostra rotulada como falha. Esses números avaliam o detector contra os rótulos sintéticos daquela execução.

## Benchmark reproduzível

O benchmark compara três métodos nos mesmos cenários:

1. `hard_limits`: limites operacionais;
2. `robust_rules_mad`: limites, MAD e sensor travado;
3. `isolation_forest`: modelo treinado apenas em telemetria nominal.

Depois de iniciar o ambiente local, instale os extras e execute:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[experiments]"
.\.venv\Scripts\python.exe -m experiments.benchmark --seeds 7 13 29 --count 90
```

O resumo é exibido no terminal e os resultados por cenário, método e semente são gravados em `reports/benchmark_results.csv`. As métricas incluem precision, recall, F1, taxa de falsos positivos, episódios falsos por hora de fluxo e latência de detecção. Um episódio agrupa falsos positivos consecutivos na mesma métrica.

Os resultados são sintéticos e dependem dos limites e parâmetros escolhidos. Eles servem para comparar métodos neste simulador, não para afirmar desempenho em dados de missão.

## API

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/` | Painel de controle |
| `POST` | `/telemetry` | Valida e persiste um lote de até 2.000 medições |
| `GET` | `/telemetry` | Consulta por período, subsistema e componente |
| `GET` | `/alerts` | Consulta alertas por estado e severidade |
| `GET` | `/components` | Últimas medições e estado agregado dos componentes |
| `GET` | `/simulator/scenarios` | Lista cenários disponíveis |
| `POST` | `/simulator/run` | Gera telemetria e executa uma simulação |
| `GET` | `/health` | Verifica a conexão com o banco |
| `GET` | `/metrics` | Métricas da aplicação em JSON |
| `GET` | `/metrics/prometheus` | Métricas no formato Prometheus |

Exemplo de simulação pela API usando PowerShell:

```powershell
$body = @{ scenario = "comm_loss"; count = 90; seed = 7 } | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/simulator/run `
  -ContentType "application/json" `
  -Body $body
```

Uma leitura precisa de timestamp com fuso horário, identificação da espaçonave, subsistema, componente, métrica, valor e unidade. Valores ausentes são guardados como `null`; eles não geram alertas nem resolvem alertas ativos. Leituras duplicadas com a mesma identidade e timestamp são ignoradas. Leituras atrasadas são avaliadas pelo timestamp do evento e não usam medições futuras como histórico.

## Testes

Instale os extras de desenvolvimento e execute a suíte:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
```

Os testes cobrem detecção, geração reproduzível, duplicatas, dados ausentes e atrasados, painel, métricas e indisponibilidade do banco. O GitHub Actions executa a suíte em Python 3.11 e 3.12 em cada push e pull request.

## Estrutura do repositório

```text
src/spaceops/          API, banco, detecção, simulador e painel web
experiments/           benchmark offline
tests/                 testes unitários e de integração
scripts/               inicializador local para Windows
.github/workflows/     CI com GitHub Actions
Dockerfile             imagem da API
docker-compose.yml     API e PostgreSQL
pyproject.toml         dependências e configuração do projeto
```

## Limites conhecidos

- Os dados são sintéticos e os limites são exemplos didáticos.
- A aplicação não possui autenticação e foi preparada para execução local e demonstração.
- O detector experimental pode produzir falsos positivos ou perder falhas; seus resultados devem ser interpretados junto com a configuração do experimento.
- O projeto não é software de voo nem sistema de segurança.
