# Instalacao no Raspberry Pi (operacao autonoma no campo)

Este documento descreve como por o dispositivo a correr um ciclo completo
(sincronizar modelo -> inferencia -> enviar resultados -> desligar) a cada
arranque, alimentado por painel solar/bateria.

Assume-se o projecto em `/home/vasco/tese/modelo2`, o utilizador `vasco` e o
ambiente virtual ja existente em `/home/vasco/tese/modelo2/venv`.

---

## 1. Preparacao

```bash
cd /home/vasco/tese/modelo2
source venv/bin/activate
python run_cycle.py --config device_config.json
```

Com o bloco `power` por omissao (`"enabled": false`, `"dry_run": true`) o ciclo
corre do principio ao fim mas **nao desliga a maquina** — apenas escreve no log
os comandos que executaria. Confirmar em `logs/cycle.log` que:

- a sincronizacao respondeu (ou falhou de forma controlada, sem parar o ciclo);
- foi criada uma pasta em `runs/<run_id>/` com `summary.json` e `detections.json`;
- o envio dos resultados foi feito ou ficou em fila em `pending_uploads/`.

Só depois desta verificacao se deve activar a gestao de energia.

---

## 2. Instalar o servico systemd

```bash
sudo cp /home/vasco/tese/modelo2/install/tese-cycle.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable tese-cycle.service
```

Correr uma vez a mao para validar:

```bash
sudo systemctl start tese-cycle.service
systemctl status tese-cycle.service
journalctl -u tese-cycle.service -n 50 --no-pager
```

O servico e `Type=oneshot` e esta em `WantedBy=multi-user.target`: corre **uma
vez por cada arranque** do sistema. E exactamente o comportamento pretendido —
cada despertar equivale a um ciclo.

Se o utilizador/caminhos forem diferentes, editar `User=`, `Group=`,
`WorkingDirectory=` e `ExecStart=` no ficheiro `.service`.

---

## 3. Permitir `shutdown` e `rtcwake` sem palavra-passe

O ciclo desliga a maquina no fim, mas corre como utilizador normal. E preciso
uma regra de sudoers restrita apenas a esses dois comandos:

```bash
sudo visudo -f /etc/sudoers.d/tese-power
```

Conteudo:

```
vasco ALL=(root) NOPASSWD: /sbin/shutdown, /usr/sbin/rtcwake, /sbin/rtcwake
```

```bash
sudo chmod 440 /etc/sudoers.d/tese-power
```

Confirmar os caminhos reais no sistema (`which shutdown rtcwake`) e ajustar a
linha. Testar sem desligar nada:

```bash
sudo -n rtcwake -m show
```

No modo `rtcwake` o `power_manager.py` escreve tambem directamente em
`/sys/class/rtc/rtc0/wakealarm`. Esse ficheiro pertence ao root; se a escrita
falhar fica registada no log e o `rtcwake -m off -s <segundos>` (executado com
sudo) continua a ser suficiente. Em alternativa, dar acesso via regra udev:

```
# /etc/udev/rules.d/99-rtc-wakealarm.rules
SUBSYSTEM=="rtc", KERNEL=="rtc0", GROUP="vasco", MODE="0660"
```

---

## 4. Activar a gestao de energia

Editar o bloco `power` em `device_config.json`:

```json
"power": {
  "mode": "shutdown_only",
  "enabled": true,
  "dry_run": false,
  "interval_minutes": 30,
  "rtc_device": "rtc0"
}
```

- `mode` — `"disabled"`, `"rtcwake"` ou `"shutdown_only"` (ver seccao 5).
- `enabled` + `dry_run` — dupla travessa de seguranca. So com
  `enabled: true` **e** `dry_run: false` e que a maquina desliga mesmo.
- `interval_minutes` — intervalo entre ciclos; define a hora do proximo
  despertar.

Para voltar ao modo de desenvolvimento basta por `"mode": "disabled"` (a
maquina nunca desliga) ou `"dry_run": true`.

---

## 5. As duas opcoes de hardware suportadas

### Opcao A — placa com RTC (PiSugar, DS3231, ...) → `mode: "rtcwake"`

O proprio Pi programa o alarme e desliga-se:

1. `power_manager.py` escreve o instante do proximo despertar em
   `/sys/class/rtc/rtc0/wakealarm`;
2. executa `sudo rtcwake -m off -s <segundos> -d rtc0`;
3. o RTC volta a ligar a placa no instante programado e o systemd corre o
   `tese-cycle.service` no arranque.

Requisitos: RTC com bateria propria e capacidade de ligar a alimentacao
(nem todos os HAT o fazem — confirmar na documentacao da placa). Verificar com:

```bash
ls /sys/class/rtc/
sudo hwclock -r
sudo rtcwake -m show
```

Vantagem: intervalos precisos e configuraveis por software.

### Opcao B — temporizador externo / controlador solar → `mode: "shutdown_only"`

Nao existe RTC capaz de religar a placa. O ciclo apenas faz um desligamento
limpo (`sudo shutdown -h now`) e o **hardware externo** repoe a energia:

- controlador de carga solar com saida temporizada, ou
- rele/temporizador ciclico (por exemplo um timer que liga a saida 5 min a cada
  30 min), ou
- placa de gestao de energia com temporizador proprio.

Quando a energia volta, o Pi arranca, o systemd corre o `tese-cycle.service`,
o ciclo executa e desliga outra vez. O `interval_minutes` deve ser coerente com
o periodo configurado no temporizador externo (serve sobretudo para registo no
log e para o modo continuo).

Cuidado importante: garantir que o tempo em que a energia esta ligada e
suficiente para o ciclo completo (arranque + sincronizacao + `session.duration_seconds`
+ envio + shutdown), caso contrario o corte apanha o cartao SD a escrever.

---

## 6. Diagnostico

```bash
tail -f /home/vasco/tese/modelo2/logs/cycle.log        # ciclo completo
tail -f /home/vasco/tese/modelo2/logs/inference.log    # inferencia
tail -f /home/vasco/tese/modelo2/logs/sync.log         # sincronizacao de modelos
ls /home/vasco/tese/modelo2/runs/                      # sessoes gravadas
ls /home/vasco/tese/modelo2/pending_uploads/           # relatorios por enviar
journalctl -u tese-cycle.service -b                    # arranque actual
```

Se `pending_uploads/` estiver a crescer, o dispositivo nao esta a conseguir
falar com o servidor: confirmar `server_url`, `api_key` e a rede. Os ficheiros
sao reenviados sozinhos, do mais antigo para o mais recente, assim que houver
ligacao.
