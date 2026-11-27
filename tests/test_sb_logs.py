"""S1 de SDD_sin_parte_gratuita_iter2.md: D-SB-3 (CA-SB-5, parte de `_run_fund_card`; la de
`_run_basic_card` es de S4b), CS-SB-3 (unidad) y BL-13 (CA-SB-6). Sin red real."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import httpx
import pytest

from investbot import bot, query_handler

from .rt_helpers import FH_KEY, UA
from .test_rt_ficha_handler import FW
from .test_rt_handler_flujo import _reset, conn_factory, seed_both  # noqa: F401

CANARY = "CANARY-SB-TEXTO-DE-RED https://finnhub.io/api/v1/quote?token=" + FH_KEY


@pytest.mark.parametrize("error", [RuntimeError, ValueError, httpx.ConnectError], ids=lambda e: e.__name__)
async def test_sb_ca5_la_ficha_de_fondo_registra_con_logger_error_sin_exc_info(
    conn_factory, monkeypatch, caplog, error
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    monkeypatch.setattr(w.clients.market_data, "fetch", AsyncMock(side_effect=error(CANARY)))
    caplog.set_level(logging.DEBUG)
    text, kwargs = await w.say("smh")
    assert (text, kwargs) == (query_handler.GENERIC_ERROR_MSG, {})
    records = [r for r in caplog.records if r.name == "investbot.query_handler" and r.levelno >= logging.ERROR]
    assert len(records) == 1
    record = records[0]
    assert record.levelno == logging.ERROR
    assert record.exc_info is None and record.exc_text is None and record.stack_info is None
    assert record.getMessage().endswith(f"{error.__name__} SMH")


async def test_sb_cs3_el_log_de_la_ficha_de_fondo_no_lleva_key_ua_url_ni_texto_de_red(
    conn_factory, monkeypatch, caplog
):
    seed_both(funds=("SMH",))
    w = FW(conn_factory)
    monkeypatch.setattr(w.clients.market_data, "fetch", AsyncMock(side_effect=RuntimeError(CANARY)))
    caplog.set_level(logging.DEBUG)
    await w.say("smh")
    propios = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("investbot"))
    for prohibido in ("CANARY", FH_KEY, UA, "http", "token", "Traceback"):
        assert prohibido not in propios, prohibido
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("investbot"))


# =============================== CA-SB-6 (BL-13) =================================

NOISY = ("httpx", "httpcore", "telegram")


async def one_request():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))) as c:
        await c.get("https://example.test/ping")


def noisy_records(caplog):
    return [r for r in caplog.records if r.name.split(".")[0] in NOISY and r.levelno < logging.WARNING]


@pytest.mark.parametrize("level", ["DEBUG", "INFO"])
async def test_sb_ca6_con_log_level_bajo_configure_logging_silencia_httpx_httpcore_y_telegram(
    monkeypatch, caplog, level
):
    monkeypatch.setenv("LOG_LEVEL", level)
    loggers = [logging.getLogger(n) for n in NOISY]
    guardados = [lg.level for lg in loggers]
    root = logging.getLogger()
    root_level, root_handlers = root.level, list(root.handlers)
    try:
        for lg in loggers:
            lg.setLevel(logging.NOTSET)
        caplog.set_level(logging.DEBUG)
        await one_request()
        assert noisy_records(caplog), "control: sin configure_logging, httpx si registra INFO"
        caplog.clear()
        bot.configure_logging()
        caplog.set_level(logging.DEBUG)
        await one_request()
        assert not noisy_records(caplog)
        assert all(lg.getEffectiveLevel() >= logging.WARNING for lg in loggers)
    finally:
        for lg, nivel in zip(loggers, guardados):
            lg.setLevel(nivel)
        root.setLevel(root_level)
        root.handlers[:] = root_handlers
