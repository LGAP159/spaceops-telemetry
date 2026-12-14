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

No painel, selecione um cenário — por exemplo, **Superaquecimento** — e clique em **Iniciar simulação**. O gráfico, os alertas e o estado dos componentes são atualizados, e o painel apresenta métricas da execução. A execução também fica salva para você pausar e reproduzir o incidente na linha do tempo.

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

- **Geração de telemetria:** modelo híbrido que integra uma dinâmica térmica simplificada e estado da bateria, varia carga de trabalho e exposição solar, acrescenta ruído reproduzível e injeta falhas controladas.
- **Injeção de falhas:** superaquecimento, queda de tensão, sensor travado, perda de comunicação e degradação gradual, além de um cenário nominal.
- **Pipeline de ingestão:** validação com Pydantic, persistência com SQLAlchemy e consultas por período e subsistema.
- **Detecção explicável:** limites por componente e modo operacional, sensor travado, mediana/MAD, EWMA e CUSUM.
- **Investigação:** painel com séries temporais, estado dos componentes, alertas e resultados de cada simulação.
- **Replay de incidente:** histórico selecionável por execução, reprodução quadro a quadro, gráfico sincronizado e CubeSat didático em 3D que pode ser girado com o mouse. Os módulos mudam de estado conforme a falha é injetada e detectada.
- **Resiliência:** tratamento de leituras duplicadas, valores ausentes, timestamps atrasados e indisponibilidade do banco.
- **Observabilidade:** latência, erros, contadores de ingestão e alertas em JSON e no formato Prometheus.
- **Experimentos:** comparação com treino, calibração e teste separados, 30 sementes de teste, ICs bootstrap e comparação pareada; adaptador opcional para SMAP/MSL.
- **Rastreabilidade:** cada leitura registra origem (`synthetic`, `public_dataset`, `operational` ou `unknown`), modo e, quando aplicável, dataset/canal de origem.
- **Ciclo de alertas:** episódios têm severidade, ID de correlação, contagem de ocorrências, resolução e motivo de encerramento.

## Arquitetura

```mermaid
flowchart LR
    Sim[Simulador rotulado] --> API[FastAPI: validação e ingestão]
    API --> Rules[Limites por modo + MAD + EWMA/CUSUM com baseline fixo]
    API --> DB[(SQLite local ou PostgreSQL)]
    Rules --> Alerts[Histórico de alertas]
    DB --> Panel[Painel de missão]
    Alerts --> Panel
    API --> Metrics[Métricas JSON / Prometheus]
    Bench[Benchmark offline] --> Compare[Hard limits vs MAD vs EWMA/CUSUM vs Isolation Forest]
```

O gerador separa a evolução de um estado nominal da aplicação das falhas em `src/spaceops/dynamics.py` e `src/spaceops/simulator.py`. A dinâmica térmica usa a forma simplificada `C·dT/dt = Q_in − Q_out`; parâmetros térmicos e período orbital ilustrativo (90 minutos) ficam agrupados em `DynamicsParameters`. A fase orbital avança pelo tempo simulado, independente da quantidade de amostras pedida. Carga elétrica, geração solar, tensão e estado da bateria são acoplados de forma simplificada e geram séries visíveis no painel. É um modelo didático: os parâmetros ainda não foram calibrados contra uma espaçonave e não representam órbita ou atitude validadas.

Os envelopes editáveis ficam em `src/spaceops/operational_limits.toml`, com valores padrão e sobreposições por subsistema, componente e modo (`nominal`, `safe_mode`, `high_power`). Edite o arquivo e reinicie a API para carregar novos valores. O painel consulta a configuração ativa para desenhar o limite correto. Esses limites são exemplos didáticos, não envelopes aprovados para missão.

O detector sequencial separa calibração de monitoramento. Uma linha de base nominal (média e desvio-padrão) é salva por espaçonave, componente, métrica, modo, origem e execução; EWMA e CUSUM atualizam estado persistente a cada leitura posterior, sem recalcular a referência a partir da janela recente. Leituras atrasadas continuam armazenadas e avaliadas pelas regras rígidas, mas não fazem o estado sequencial voltar no tempo. Limites operacionais e sensor travado têm prioridade; MAD continua como referência robusta local. Isolation Forest permanece fora do caminho online.

Nas simulações com pelo menos dez leituras nominais antes da falha, o demonstrador calibra temperatura e carga elétrica com as primeiras dez observações. Esses sinais foram escolhidos por serem quase estacionários neste modelo. Geração solar, bateria, atitude e comunicação têm perfis temporais esperados; o demo não os envia aos gráficos de controle sem uma etapa de remoção de tendência/fase. Para ingestão externa, escolha uma janela nominal com pelo menos dez amostras, chame `POST /detectors/calibrate` e consulte o resultado em `GET /detectors/baselines`. Recalibrar exige `replace=true` e reinicia o estado EWMA/CUSUM daquela série. Esta janela é uma decisão operacional: examine os dados e evite períodos contaminados por falha antes de aprová-la.

## Replay de incidente

Cada execução do simulador recebe um `run_id` e esse identificador é gravado junto com suas leituras e alertas. O painel agrupa as medições pelos timestamps, permite escolher a velocidade, pausar e arrastar a linha do tempo; o cursor do gráfico e os estados dos módulos acompanham o instante selecionado. As execuções ficam disponíveis depois de reiniciar a aplicação.

O modelo da espaçonave é uma ilustração didática em CSS 3D, sem dependência gráfica adicional. Amarelo indica falha injetada que ainda não foi sinalizada; vermelho representa um alerta do detector; verde representa estado nominal. A visualização não representa geometria, atitude nem dinâmica orbital reais.

## Cenários e indicadores

| Cenário | Comportamento injetado |
| --- | --- |
| `normal` | Leituras nominais com ruído |
| `overheating` | Temperatura do computador de bordo aumenta e a carga elétrica cresce como sintoma acoplado |
| `voltage_drop` | Tensão da unidade de distribuição cai rapidamente |
| `sensor_stuck` | Temperatura do sensor permanece constante |
| `comm_loss` | Sinal do rádio cai abaixo da faixa operacional |
| `gradual_degradation` | Tensão se degrada progressivamente |

As simulações incluem rótulos conhecidos, pois o próprio gerador injeta a falha. Em superaquecimento, o rótulo `is_injected_fault` marca a temperatura como origem e `is_anomaly` também marca o aumento persistente da carga elétrica como sintoma secundário. A resposta de `POST /simulator/run` apresenta matriz de confusão, precisão, recall, F1, taxa de falsos alarmes e latência até a primeira detecção de uma amostra rotulada como falha. Esses números avaliam o detector contra os rótulos sintéticos daquela execução; ainda não existe um classificador que infira a causa raiz a partir das correlações.

## Benchmark reproduzível

O benchmark sintético compara quatro métodos nos mesmos cenários. Para EWMA/CUSUM, os sinais sintéticos cíclicos são excluídos até existir um modelo de fase ou remoção de tendência, pois uma carta de controle estacionária dispara alarmes durante variações orbitais esperadas. No adaptador público, o canal selecionado continua univariado e requer uma calibração nominal própria.

1. `hard_limits`: limites operacionais;
2. `robust_rules_mad`: limites, MAD e sensor travado;
3. `ewma_cusum`: regras robustas mais gráficos de controle sequenciais;
4. `isolation_forest`: modelo ajustado com telemetria nominal.

Depois de iniciar o ambiente local, instale os extras e execute:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[experiments]"
.\.venv\Scripts\python.exe -m experiments.benchmark --count 90
```

Por padrão, o experimento usa sementes disjuntas: 20 para treino nominal, 10 para calibração nominal e 30 para teste. O limiar do Isolation Forest é calibrado no conjunto de validação para um orçamento declarado de 1% de falsos alarmes; `contamination="auto"` evita esconder uma taxa presumida dentro do treinamento. Você pode ajustar essas listas e o orçamento pelos argumentos `--training-seeds`, `--validation-seeds`, `--seeds` e `--validation-false-alarm-budget`.

São gerados `reports/benchmark_results.csv` (cada execução), `reports/benchmark_summary.csv` (médias e IC bootstrap de 95%) e `reports/benchmark_f1_comparisons.csv` (diferenças de F1 pareadas entre todos os pares de métodos, por cenário). Um IC que exclui zero é um sinal descritivo de diferença neste experimento, não uma prova universal de superioridade; não há correção de múltiplas comparações. Métricas incluem precision, recall, F1, taxa e episódios falsos por hora de fluxo e latência.

#### Execução de referência

O snapshot versionado em `reports/` foi gerado em 14/12/2026 com os padrões acima: 20 sementes de treino, 10 de calibração e 30 de teste, 90 passos por cenário. São resultados exclusivamente sintéticos e reproduzíveis pelo comando anterior.

| Cenário | EWMA/CUSUM F1 (IC95%) | Regras + MAD F1 (IC95%) | Limites F1 | Isolation Forest F1 (IC95%) |
| --- | ---: | ---: | ---: | ---: |
| Perda de comunicação | 0,996 [0,994–0,998] | 0,998 [0,996–1,000] | 1,000 | 0,609 [0,575–0,642] |
| Degradação gradual | 0,940 [0,936–0,944] | 0,941 [0,938–0,944] | 0,787 [0,786–0,789] | 0,697 [0,682–0,711] |
| Superaquecimento | 0,978 [0,977–0,980] | 0,276 [0,268–0,285] | n/a | 0,856 [0,847–0,864] |
| Sensor travado | 0,998 [0,995–0,999] | 0,998 [0,996–0,999] | n/a | 0,933 [0,917–0,946] |
| Queda de tensão | 0,983 [0,981–0,986] | 0,985 [0,983–0,987] | 0,886 [0,884–0,888] | 0,927 [0,913–0,940] |

No cenário nominal, a taxa de episódios falsos foi 2,504 por hora de fluxo para EWMA/CUSUM, 1,541 para Regras + MAD, 0 para limites e 41,027 para Isolation Forest. O resultado indica que os gráficos de controle ajudam a reconhecer sintomas acoplados no cenário de superaquecimento, mas não melhoram todos os casos e ainda geram alarmes falsos. Use-o como diagnóstico do protótipo, não como evidência de desempenho em missão.

Consulte as [execuções detalhadas](reports/benchmark_results.csv), o [resumo com intervalos de confiança](reports/benchmark_summary.csv) e as [comparações pareadas](reports/benchmark_f1_comparisons.csv) para métricas e limitações por cenário.

Os resultados deste comando continuam sintéticos e dependem do modelo e dos parâmetros escolhidos. Use o benchmark de dados públicos abaixo para uma avaliação independente.

### Benchmark público NASA SMAP/MSL

O adaptador lê o formato Telemanom: arquivos `.npy` separados em `train/` e `test/`, um recurso por execução (índice 0 por padrão) e intervalos inclusivos de anomalia em `labeled_anomalies.csv`. O repositório original descreve os dados como anonimizados e com valores escalados; por isso o adaptador cria timestamps relativos a 1 Hz, apenas para manter a ordem temporal, e não inventa unidades físicas. Use `--channel` para escolher outro arquivo e `--feature-index` para escolher uma coluna de arrays bidimensionais; o índice fica registrado na origem (`S-1:feature-1`, por exemplo) e nos resultados. A avaliação atual é univariada: selecionar uma coluna não equivale a avaliar sinais multivariados em conjunto.

Obtenha os dados conforme as instruções do [repositório Telemanom](https://github.com/khundman/telemanom) — o download do pacote de arrays pode requerer uma conta/chave Kaggle — e execute:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[experiments]"
.\.venv\Scripts\python.exe -m experiments.benchmark_telemanom --data-root ..\telemanom --channel S-1 --feature-index 0
```

O treino e a calibração usam trechos cronológicos separados do split oficial de treino; o split oficial de teste e seus rótulos são reservados para avaliação. O resultado inclui métricas por ponto, recall por evento e taxa de falsos alarmes. Os arquivos do dataset não são copiados para este repositório. SMAP/MSL serve como validação externa de algoritmos, mas não replica os subsistemas do CubeSat sintético.

Os resultados experimentais devem ser gerados no ambiente de quem executa o projeto. Este repositório não contém os arrays públicos nem publica métricas SMAP/MSL; portanto, nenhuma conclusão sobre desempenho externo é presumida. Sem os dados, o adaptador é validado com arrays sintéticos de teste, incluindo a seleção explícita de recurso.

## API

| Método | Rota | Descrição |
| --- | --- | --- |
| `GET` | `/` | Painel de controle |
| `POST` | `/telemetry` | Valida e persiste um lote de até 3.500 medições |
| `GET` | `/telemetry` | Consulta por período, subsistema e componente |
| `GET` | `/alerts` | Consulta alertas por estado, severidade e ID de correlação |
| `GET` | `/components` | Últimas medições e estado agregado dos componentes |
| `GET` | `/simulator/scenarios` | Lista cenários disponíveis |
| `GET` | `/operational-limits?operating_mode=nominal` | Retorna limites efetivos configurados para o modo |
| `POST` | `/detectors/calibrate` | Estima e salva uma linha de base nominal para uma série |
| `GET` | `/detectors/baselines` | Consulta baselines fixas e estado EWMA/CUSUM atual |
| `POST` | `/simulator/run` | Gera telemetria e executa uma simulação |
| `GET` | `/simulations` | Lista as execuções salvas |
| `GET` | `/simulations/{run_id}/replay` | Retorna leituras, alertas e indicadores de uma execução |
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

Exemplo de calibração supervisionada para uma janela nominal já persistida:

```powershell
$calibration = @{
  spacecraft_id = "DEMO-01"; subsystem = "THERMAL"; component = "OBC"
  metric = "temperature_c"; operating_mode = "nominal"
  data_origin = "operational"; start = "2026-12-01T00:00:00Z"; end = "2026-12-01T01:00:00Z"
  min_samples = 10
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/detectors/calibrate `
  -ContentType "application/json" -Body $calibration
```

O contexto também pode incluir `source_dataset`, `source_channel` e `simulation_run_id`; use os mesmos valores enviados na telemetria. Uma segunda calibração para o mesmo contexto retorna conflito, a menos que `replace = $true` seja informado. A troca apaga o estado acumulado dos gráficos de controle para essa série.

Uma leitura precisa de timestamp com fuso horário, identificação da espaçonave, subsistema, componente, métrica, valor e unidade. O campo `data_origin` identifica telemetria sintética, dataset público, operacional ou desconhecida; leituras API sem origem explícita ficam como `unknown`. Valores ausentes são guardados como `null`; eles não geram alertas nem resolvem alertas ativos. Leituras duplicadas com a mesma identidade e timestamp são ignoradas. Leituras atrasadas são avaliadas pelo timestamp do evento e não usam medições futuras como histórico. Na primeira inicialização após atualizar de uma versão anterior, novas colunas são adicionadas sem apagar as leituras antigas; sua origem histórica é marcada como desconhecida.

### Chave de API para execução em rede

Por padrão, o modo local não exige chave. Antes de expor o serviço em rede, configure uma chave no ambiente PowerShell antes de iniciar a aplicação:

```powershell
$env:SPACEOPS_API_KEY = "substitua-por-um-segredo-longo"
.\scripts\start-demo.cmd
```

O middleware protege as rotas da API com `X-API-Key`; o painel pede a chave uma vez e a mantém somente na sessão atual do navegador. O Compose repassa a mesma variável ao container. Esta chave compartilhada é uma proteção básica; para implantação real, use TLS, gestão de segredos, identidades por usuário e controle de acesso adequado.

### Retenção e crescimento

Há índices para consultas temporais, subsistema, componente/métrica, execução e contexto do detector. O banco não apaga dados automaticamente. Para estimar o que está elegível após 90 dias, use o dry-run:

```powershell
.\.venv\Scripts\python.exe -m spaceops.maintenance --older-than-days 90
```

Somente após revisar a contagem, acrescente `--apply` para apagar medições operacionais antigas, alertas resolvidos antigos, baselines/estados sem atividade recente e execuções antigas sem alertas ativos. Execuções com alerta ativo são preservadas. Faça backup antes de aplicar retenção em qualquer ambiente importante.

## Testes

Instale os extras de desenvolvimento e execute a suíte:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
```

O extra de desenvolvimento instala `httpx2`: a versão atual do `TestClient` do Starlette é baseada nessa distribuição. A CI instala também `.[experiments]` para verificar os imports e os adaptadores experimentais. Consulte a [documentação de TestClient do Starlette](https://starlette.dev/testclient/) antes de substituir essa dependência.

Os testes cobrem baseline fixa e estado incremental, dinâmica térmica e elétrica, geração reproduzível, retenção em dry-run/aplicação, seleção de recurso no adaptador SMAP/MSL, duplicatas, dados ausentes e atrasados, painel, métricas e indisponibilidade do banco. O GitHub Actions executa a suíte em Python 3.11 e 3.12 em cada push e pull request.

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

- Os cenários operacionais do simulador são sintéticos; o benchmark SMAP/MSL é opcional e requer baixar os dados públicos separadamente.
- Os gráficos EWMA/CUSUM usam uma baseline fixa por contexto; a seleção da janela nominal ainda exige avaliação humana e os parâmetros de controle são demonstrativos.
- O adaptador SMAP/MSL atual avalia um recurso por vez; modelagem multivariada e diagnóstico causal entre subsistemas são etapas futuras, ainda não resultados demonstrados.
- A autenticação por chave compartilhada é opcional e adequada apenas para proteção básica; implantação pública exige TLS, gestão de segredos e controle de acesso mais completo.
- O detector experimental pode produzir falsos positivos ou perder falhas; seus resultados devem ser interpretados junto com a configuração do experimento.
- O projeto não é software de voo nem sistema de segurança.
