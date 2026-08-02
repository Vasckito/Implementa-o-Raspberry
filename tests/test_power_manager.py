# -*- coding: utf-8 -*-
"""Testes da gestao de energia: calculo do proximo despertar e travoes de seguranca."""

from datetime import datetime, timedelta, timezone

import pytest

from power_manager import PowerManager


NOW = datetime(2026, 7, 31, 10, 0, 0, tzinfo=timezone.utc)


class FakeRunner:
    def __init__(self, fail=False):
        self.commands = []
        self.fail = fail

    def __call__(self, command, check=None):
        self.commands.append(command)
        if self.fail:
            raise OSError("comando indisponivel")
        return 0


def make_manager(power_config, runner=None):
    return PowerManager(
        power_config,
        runner=runner or FakeRunner(),
        clock=lambda: NOW,
        log_message=lambda m: None,
    )


def test_proximo_despertar_usa_o_intervalo_configurado():
    manager = make_manager({"interval_minutes": 30})
    assert manager.compute_next_wake() == NOW + timedelta(minutes=30)
    assert manager.interval_seconds == 1800


def test_intervalo_fraccionario():
    manager = make_manager({"interval_minutes": 2.5})
    assert manager.interval_seconds == 150


def test_intervalo_nunca_e_zero():
    assert make_manager({"interval_minutes": 0}).interval_seconds == 1


def test_valores_por_omissao_sao_seguros():
    manager = PowerManager(None, runner=FakeRunner(), log_message=lambda m: None)
    assert manager.enabled is False
    assert manager.dry_run is True
    assert manager.will_execute is False


def test_modo_desconhecido_cai_para_disabled():
    manager = make_manager({"mode": "foo", "enabled": True, "dry_run": False})
    assert manager.mode == "disabled"
    assert manager.will_execute is False


def test_modo_disabled_nao_executa_nada():
    runner = FakeRunner()
    manager = make_manager({"mode": "disabled", "enabled": True, "dry_run": False}, runner)

    plan = manager.apply()

    assert runner.commands == []
    assert plan["executed"] is False
    assert plan["commands"] == []
    assert plan["next_wake"] == (NOW + timedelta(minutes=30)).isoformat()


def test_dry_run_apenas_descreve_os_comandos():
    runner = FakeRunner()
    manager = make_manager(
        {"mode": "shutdown_only", "enabled": True, "dry_run": True, "interval_minutes": 15},
        runner,
    )

    plan = manager.apply()

    assert runner.commands == []
    assert plan["executed"] is False
    assert plan["commands"] == ["sudo shutdown -h now"]
    assert plan["seconds_until_next_wake"] == 900


def test_enabled_false_nao_desliga_mesmo_sem_dry_run():
    runner = FakeRunner()
    manager = make_manager({"mode": "shutdown_only", "enabled": False, "dry_run": False}, runner)

    plan = manager.apply()

    assert runner.commands == []
    assert plan["executed"] is False


def test_shutdown_only_executa_quando_activo():
    runner = FakeRunner()
    manager = make_manager({"mode": "shutdown_only", "enabled": True, "dry_run": False}, runner)

    plan = manager.apply()

    assert runner.commands == [["sudo", "shutdown", "-h", "now"]]
    assert plan["executed"] is True


def test_rtcwake_arma_alarme_e_desliga(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = make_manager(
        {
            "mode": "rtcwake",
            "enabled": True,
            "dry_run": False,
            "interval_minutes": 20,
            "rtc_device": "rtc0",
        },
        runner,
    )

    wakealarm = tmp_path / "wakealarm"
    monkeypatch.setattr(manager, "_wakealarm_path", lambda: wakealarm)

    plan = manager.apply()

    assert plan["rtc_armed"] is True
    esperado = int((NOW + timedelta(minutes=20)).timestamp())
    assert wakealarm.read_text(encoding="utf-8").strip() == str(esperado)
    assert runner.commands == [
        ["sudo", "rtcwake", "-m", "off", "-s", "1200", "-d", "rtc0"]
    ]
    assert plan["executed"] is True


def test_rtcwake_continua_se_o_sysfs_nao_for_escrivel(tmp_path, monkeypatch):
    runner = FakeRunner()
    manager = make_manager({"mode": "rtcwake", "enabled": True, "dry_run": False}, runner)
    monkeypatch.setattr(
        manager, "_wakealarm_path", lambda: tmp_path / "inexistente" / "wakealarm"
    )

    plan = manager.apply()

    assert plan["rtc_armed"] is False
    # O rtcwake com sudo continua a ser tentado: e ele que desliga a placa.
    assert plan["executed"] is True
    assert runner.commands


def test_falha_do_comando_nao_levanta_e_fica_registada():
    runner = FakeRunner(fail=True)
    manager = make_manager({"mode": "shutdown_only", "enabled": True, "dry_run": False}, runner)

    plan = manager.apply()

    assert plan["executed"] is False
    assert runner.commands == [["sudo", "shutdown", "-h", "now"]]


def test_sleep_until_next_cycle_usa_o_intervalo():
    dormidas = []
    manager = PowerManager(
        {"mode": "disabled", "interval_minutes": 10},
        runner=FakeRunner(),
        clock=lambda: NOW,
        sleeper=dormidas.append,
        log_message=lambda m: None,
    )

    assert manager.sleep_until_next_cycle() == 600
    assert dormidas == [600]


@pytest.mark.parametrize("mode", ["disabled", "rtcwake", "shutdown_only"])
def test_apply_devolve_sempre_o_plano(mode):
    plan = make_manager({"mode": mode}).apply()
    assert plan["mode"] == mode
    assert "next_wake" in plan
