# -*- coding: utf-8 -*-
"""
Gestao de energia para operacao autonoma (solar/bateria).

Modos suportados no bloco "power" do device_config.json:

  "disabled"      - nao desliga nada (modo de desenvolvimento/continuo).
  "rtcwake"       - arma o alarme do RTC (/sys/class/rtc/<dev>/wakealarm) e
                    desliga com `rtcwake -m off -s <segundos>`. Requer placa
                    com RTC (PiSugar, DS3231, ...).
  "shutdown_only" - `sudo shutdown -h now`, deixando a reposicao de energia a
                    cargo do hardware externo (controlador solar / temporizador
                    com rele). O Pi volta a correr o ciclo no arranque via
                    systemd.

Por seguranca nada e executado enquanto "enabled" for false ou "dry_run" for
true (valores por omissao), para que testes e ensaios nunca desliguem a maquina.
"""

import logging
import shlex
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

VALID_MODES = ("disabled", "rtcwake", "shutdown_only")

DEFAULT_POWER_CONFIG = {
    "mode": "shutdown_only",
    "enabled": False,
    "dry_run": True,
    "interval_minutes": 30,
    "rtc_device": "rtc0",
}


class PowerManager:
    def __init__(self, power_config=None, runner=None, clock=None, sleeper=None, log_message=None):
        config = dict(DEFAULT_POWER_CONFIG)
        config.update(power_config or {})

        self.mode = config.get("mode", "shutdown_only")
        if self.mode not in VALID_MODES:
            logging.warning("Modo de energia desconhecido '%s', a usar 'disabled'", self.mode)
            self.mode = "disabled"

        self.enabled = bool(config.get("enabled", False))
        self.dry_run = bool(config.get("dry_run", True))
        self.interval_minutes = float(config.get("interval_minutes", 30))
        self.rtc_device = config.get("rtc_device", "rtc0")

        self._runner = runner or subprocess.run
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleeper = sleeper
        self.log = log_message or logging.info

    @property
    def interval_seconds(self):
        return max(1, int(self.interval_minutes * 60))

    @property
    def will_execute(self):
        """So actua com o modo activo, fora de dry-run e num modo que desliga."""
        return self.enabled and not self.dry_run and self.mode != "disabled"

    def compute_next_wake(self, now=None):
        now = now or self._clock()
        return now + timedelta(seconds=self.interval_seconds)

    def _wakealarm_path(self):
        return Path(f"/sys/class/rtc/{self.rtc_device}/wakealarm")

    def _planned_commands(self, seconds):
        if self.mode == "rtcwake":
            return [
                ["sudo", "rtcwake", "-m", "off", "-s", str(seconds), "-d", self.rtc_device],
            ]
        if self.mode == "shutdown_only":
            return [["sudo", "shutdown", "-h", "now"]]
        return []

    def _arm_rtc_alarm(self, next_wake):
        """Escreve o alarme no RTC antes do shutdown (rede de seguranca)."""
        path = self._wakealarm_path()
        epoch = int(next_wake.timestamp())
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("0\n")
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"{epoch}\n")
            self.log(f"Alarme RTC armado em {path} para {next_wake.isoformat()}")
            return True
        except OSError as exc:
            self.log(f"Nao foi possivel armar o alarme RTC em {path}: {exc}")
            return False

    def _run(self, command):
        self.log(f"A executar: {shlex.join(command)}")
        try:
            self._runner(command, check=True)
            return True
        except Exception as exc:
            self.log(f"Comando de energia falhou ({shlex.join(command)}): {exc}")
            return False

    def apply(self, now=None):
        """Arma o proximo despertar e desliga, conforme o modo configurado.

        Devolve sempre um dicionario com o plano, mesmo em dry-run, para que o
        ciclo possa registar o que teria acontecido.
        """
        now = now or self._clock()
        next_wake = self.compute_next_wake(now)
        seconds = self.interval_seconds
        commands = self._planned_commands(seconds)

        plan = {
            "mode": self.mode,
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "interval_minutes": self.interval_minutes,
            "next_wake": next_wake.isoformat(),
            "seconds_until_next_wake": seconds,
            "commands": [shlex.join(c) for c in commands],
            "executed": False,
            "rtc_armed": False,
        }

        if self.mode == "disabled":
            self.log(
                "Modo de energia 'disabled': a maquina fica ligada, "
                f"proximo ciclo previsto para {next_wake.isoformat()}"
            )
            return plan

        if not self.will_execute:
            self.log(
                f"Modo de energia '{self.mode}' em simulacao "
                f"(enabled={self.enabled}, dry_run={self.dry_run}). "
                f"Comandos que seriam executados: {plan['commands']}"
            )
            return plan

        if self.mode == "rtcwake":
            plan["rtc_armed"] = self._arm_rtc_alarm(next_wake)

        executed = True
        for command in commands:
            if not self._run(command):
                executed = False
                break

        plan["executed"] = executed
        return plan

    def sleep_until_next_cycle(self):
        """Espera pelo proximo ciclo sem desligar (usado no modo 'disabled')."""
        seconds = self.interval_seconds
        self.log(f"A aguardar {seconds}s pelo proximo ciclo (modo continuo)")
        if self._sleeper is not None:
            self._sleeper(seconds)
            return seconds

        import time

        time.sleep(seconds)
        return seconds
