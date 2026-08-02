# Adicoes ao servidor VascoCloud

Esta pasta **nao faz parte do codigo que corre no Raspberry Pi**. Contem o
endpoint que falta no servidor FastAPI (VascoCloud, no PC Windows) para receber
os resultados enviados pelo dispositivo.

## O que o dispositivo envia

`POST {server_url}/devices/{device_id}/results`
com cabecalho `X-API-Key: <api_key>` (o mesmo dos restantes endpoints seguros).

Corpo:

```json
{
  "device_id": "baffe841a31b40ec83f193eae1062b74",
  "run_id": "20260731T101500Z",
  "reported_at": "2026-07-31T10:16:02+00:00",
  "summary": {
    "run_id": "20260731T101500Z",
    "model_id": "yolo_vine",
    "version": "1.0.0",
    "started_at": "2026-07-31T10:15:00+00:00",
    "finished_at": "2026-07-31T10:16:00+00:00",
    "duration_seconds": 60.0,
    "frames": 48,
    "detections_total": 12,
    "detections_by_class": { "leaf": 10, "symptom": 2 },
    "fps": 0.8,
    "stop_reason": "duration"
  },
  "detections": [
    {
      "timestamp": "2026-07-31T10:15:03+00:00",
      "frame": 2,
      "class_id": 1,
      "class": "symptom",
      "conf": 0.91,
      "bbox": [120.4, 88.1, 210.9, 190.3]
    }
  ]
}
```

O dispositivo aceita qualquer resposta `2xx` como sucesso. Qualquer erro (`4xx`,
`5xx`, timeout, sem rede) faz com que o relatorio fique em fila localmente em
`pending_uploads/` e seja reenviado no ciclo seguinte — nada se perde por o
servidor estar em baixo.

## Como ligar ao projecto

1. Copiar `results_router.py` para dentro do VascoCloud, junto dos outros
   routers da v3 (por exemplo `app/api/v3/results.py`).

2. Corrigir o import da dependencia de autenticacao no topo do ficheiro para o
   nome real usado no `secure.py`:

   ```python
   from app.api.v3.secure import verify_api_key
   ```

   Se a dependencia se chamar de outra forma (`api_key_auth`, `get_device`, ...),
   trocar o import **e** as referencias em `Depends(...)`. O objectivo e usar
   exactamente a mesma validacao dos endpoints existentes, sem reimplementar
   autenticacao.

3. Registar o router no `main.py`, com o mesmo prefixo dos endpoints seguros
   (`/api/v3/secure`), para a rota final ficar
   `/api/v3/secure/devices/{device_id}/results`:

   ```python
   from app.api.v3 import results as results_api

   app.include_router(results_api.router, prefix="/api/v3/secure")
   ```

   Se no projecto os routers seguros ja forem incluidos a partir de um router
   agregador, basta acrescentar la o `include_router` do novo modulo, seguindo
   o mesmo padrao do `assigned-model`.

4. Confirmar o caminho de armazenamento. Por omissao os relatorios ficam em
   `_data/results/<device_id>/<timestamp>_<run_id>.json`, relativo ao directorio
   de trabalho do servidor. Se o VascoCloud ja tiver uma constante para a pasta
   `_data`, usar essa em vez do `RESULTS_DIR` definido no ficheiro.

## Verificacao

Com o servidor a correr:

```bash
curl -X POST "http://10.240.133.125:8000/api/v3/secure/devices/DEVICE_ID/results" ^
  -H "X-API-Key: 1111" -H "Content-Type: application/json" ^
  -d "{\"device_id\":\"DEVICE_ID\",\"run_id\":\"teste1\",\"summary\":{},\"detections\":[]}"
```

Resposta esperada: `201` com `{"status": "stored", ...}` e um ficheiro novo em
`_data/results/DEVICE_ID/`.

Depois, no Pi, correr `python run_cycle.py` e confirmar em `logs/cycle.log` a
mensagem `Relatorio <run_id> enviado com sucesso`.

## Notas

- O `device_id` do caminho e comparado com o do corpo e ambos sao validados
  contra `^[A-Za-z0-9_.-]{1,128}$` antes de serem usados como nome de pasta —
  evita travessia de directorios a partir de um dispositivo comprometido.
- Existe tambem um `GET /devices/{device_id}/results` para listar rapidamente o
  que ja chegou; e opcional e pode ser removido.
- Um relatorio de uma sessao longa pode trazer muitas deteccoes. Se isso vier a
  ser um problema, o passo seguinte natural e reduzir `session.duration_seconds`
  no dispositivo ou guardar as deteccoes numa base de dados em vez de JSON.
