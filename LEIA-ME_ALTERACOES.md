# Alteracoes: dispositivo autonomo de deteccao em vinha

Resumo do que foi acrescentado/alterado para o dispositivo (Raspberry Pi +
Picamera2 + YOLO/NCNN) poder operar sozinho no campo, alimentado a
solar/bateria, e para fechar o circuito com o servidor VascoCloud.

O trabalho esta organizado nos quatro eixos da parte pratica da tese:

| Eixo | Onde ficou |
|---|---|
| (i) Comunicacao com o servidor | `results_reporter.py`, `server_additions/`, `sync_manager.py` (ja existente) |
| (ii) Troca e execucao de modelos | `inference_session.py`, `run_cycle.py`, `run_current_model.py` |
| (iii) Recolha de dados para analise | `runs/<run_id>/summary.json` e `detections.json`, `pending_uploads/` |
| (iv) Optimizacao energetica | `power_manager.py`, `install/tese-cycle.service` |

---

## Ficheiros novos

| Ficheiro | Funcao |
|---|---|
| `inference_session.py` | Ciclo de inferencia reutilizavel (`run_session`), antes duplicado |
| `results_reporter.py` | Envio dos resultados para o servidor, com fila offline |
| `power_manager.py` | Desligar/despertar programado (modos `disabled`/`rtcwake`/`shutdown_only`) |
| `run_cycle.py` | Ponto de entrada de producao: um ciclo completo por despertar |
| `install/tese-cycle.service` | Unidade systemd (oneshot) que corre o ciclo em cada arranque |
| `install/README_INSTALACAO.md` | Instalacao, sudoers e as duas opcoes de hardware de energia |
| `server_additions/results_router.py` | Router FastAPI com `POST /devices/{device_id}/results` (para o VascoCloud) |
| `server_additions/README_SERVIDOR.md` | Como ligar esse router ao `main.py` do servidor |
| `tests/` | Testes pytest da filtragem, da fila de envios e da logica de energia |

## Ficheiros alterados

| Ficheiro | Alteracao |
|---|---|
| `run_current_model.py` | Continua a ser a ferramenta manual (pre-visualizacao, Ctrl+C/`q`), mas passou a chamar `inference_session.run_session()` em vez de repetir o ciclo |
| `device_config.json` | Novas chaves `results_endpoint`, `runs_dir`, `pending_uploads_dir`, `cycle_log_path`, `upload_timeout_seconds`, `session` e `power` (todas as chaves antigas mantidas) |

Nao foram alterados: `model_manager.py`, `sync_manager.py`, `active_model.json`,
`models/`, `logs/`, `run_camera.py`, `run_model.py`, `test_ncnn_*.py`.

---

## (i) Comunicacao com o servidor

Ja existia a **descida** de informacao (o dispositivo pergunta ao servidor que
modelo deve usar, em `sync_manager.py`, via
`GET /devices/{device_id}/assigned-model?task=...` com `X-API-Key`).

Faltava a **subida**: o `results_reporter.py` faz agora
`POST {server_url}/devices/{device_id}/results`, com o mesmo cabecalho
`X-API-Key` e um timeout curto (10 s por omissao), enviando o resumo da sessao
e a lista de deteccoes.

Pontos importantes para a operacao no campo:

- **Nunca levanta excepcao por falha de rede.** Sem servidor, sem Wi-Fi ou com
  erro HTTP, o relatorio e escrito em `pending_uploads/<run_id>.json`.
- **Reenvio automatico:** no inicio de cada ciclo o `run_cycle.py` chama
  `flush_pending()`, que reenvia a fila do **mais antigo para o mais recente** e
  para no primeiro erro (para nao gastar bateria a insistir enquanto esta
  offline). Cada ficheiro so e apagado depois de o servidor o aceitar.
- **A sincronizacao do modelo tambem deixou de ser bloqueante:** se o servidor
  nao responder, o erro e registado no log e o ciclo prossegue com o modelo
  local que ja esta instalado.

O endpoint do lado do servidor esta em `server_additions/results_router.py`
(nao corre no Pi). Reutiliza a dependencia de autenticacao ja existente no
`secure.py` e guarda cada relatorio em
`_data/results/<device_id>/<timestamp>_<run_id>.json`.

## (ii) Troca e execucao de modelos

A logica de troca de modelos (descarregar, validar, promover, com backup e
rollback) ja existia em `sync_manager.py`/`model_manager.py` e mantem-se
inalterada. O que mudou foi a **execucao**:

- O ciclo de captura + inferencia + filtragem vivia duplicado em
  `run_model.py` e `run_current_model.py`. Passou a existir uma unica funcao:

  ```python
  run_session(model_root, manifest, labels, config,
              duration_seconds=None, max_frames=None,
              camera_factory=None, model_factory=None) -> dict
  ```

- A camara e o modelo entram por **injeccao de dependencias**. `picamera2`,
  `ultralytics` e `cv2` so sao importados dentro das fabricas por omissao, o
  que permite testar a filtragem e a agregacao num PC sem esses pacotes.
- **A filtragem foi preservada tal como estava:** caixas com largura ou altura
  inferior a 10 px, ou area inferior a 400 px², sao descartadas, e o registo
  por frame mantem o formato `frame=N detections=N fps=N | classe conf=... box=(...)`.
- Continua a valer a regra de usar o `imgsz` do export NCNN e nao o do
  `config.json` (evita as deteccoes fantasma ja identificadas), com aviso no log
  quando os dois divergem.
- `run_current_model.py` mantem-se como ferramenta manual, com pre-visualizacao
  e paragem por `q` ou Ctrl+C, mas agora so trata da janela: o ciclo e o mesmo
  que corre em producao, logo o que se ve em bancada e o que corre no campo.

## (iii) Recolha de dados para analise

Cada sessao escreve `runs/<run_id>/` (o `run_id` e a data/hora UTC do arranque):

- `summary.json` — `model_id`, `version`, inicio/fim, duracao, numero de frames,
  total de deteccoes, deteccoes por classe, fps, motivo de paragem e parametros
  efectivos (conf/iou/imgsz/resolucao);
- `detections.json` — lista de deteccoes com `timestamp`, frame, classe
  (`class_id` + nome), confianca e `bbox`.

Os mesmos dados sao devolvidos pela funcao (para o `run_cycle.py` os enviar) e
ficam sempre no cartao SD, mesmo que o envio falhe — o dispositivo nunca perde
uma sessao por causa da rede. Isto da duas fontes para analise: os ficheiros
locais e o historico acumulado no servidor.

Uma sessao interrompida (Ctrl+C ou avaria) grava na mesma o que ja tinha
recolhido, com `stop_reason` a indicar o motivo.

## (iv) Optimizacao energetica (ligar/desligar)

Em vez de correr continuamente, o dispositivo passa a trabalhar por ciclos:
acorda, faz o trabalho, envia, desliga. O `run_cycle.py` executa, por esta
ordem:

1. sincronizar o modelo atribuido (erros de rede sao engolidos);
2. reenviar a fila de relatorios pendentes;
3. obter o modelo activo;
4. correr a sessao com os limites de `session.duration_seconds` / `session.max_frames`;
5. guardar e enviar os resultados;
6. **armar o proximo despertar e desligar.**

O passo 6 esta num `finally`: mesmo que a camara avarie ou o modelo nao carregue,
o proximo despertar e sempre planeado — caso contrario o dispositivo ficaria
ligado a esgotar a bateria ou nunca mais acordava.

O `power_manager.py` suporta tres modos, escolhidos no bloco `power` do
`device_config.json`:

- `"disabled"` — nao desliga nada; modo de desenvolvimento/continuo;
- `"rtcwake"` — escreve o alarme em `/sys/class/rtc/rtc0/wakealarm` e executa
  `rtcwake -m off -s <segundos>`; para placas com RTC (PiSugar, DS3231, ...);
- `"shutdown_only"` — `sudo shutdown -h now`, ficando a reposicao de energia a
  cargo de hardware externo (controlador solar ou temporizador com rele), com o
  systemd a correr o ciclo no arranque seguinte.

Duplo travao de seguranca: nada e executado enquanto `enabled` for `false` ou
`dry_run` for `true` (valores por omissao). Em simulacao o log fica com os
comandos que teriam sido executados e a hora do proximo despertar, calculada a
partir de `power.interval_minutes`. Assim nem os testes nem os ensaios em
bancada desligam a maquina.

---

## Como correr

Modo de desenvolvimento (nao desliga a maquina, mostra video):

```bash
cd ~/tese/modelo2
source venv/bin/activate
python run_current_model.py --duration 30
```

Ciclo de producao (uma execucao, como o systemd faz):

```bash
python run_cycle.py
```

Testes (nao precisam de camara, modelo nem rede):

```bash
pip install pytest
python -m pytest tests -q
```

A instalacao como servico, a regra de sudoers e as opcoes de hardware de
energia estao em `install/README_INSTALACAO.md`. O endpoint a acrescentar ao
servidor esta em `server_additions/README_SERVIDOR.md`.
