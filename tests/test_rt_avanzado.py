"""R5 de SDD_resolver_ticker_gratuito.md: pre-chequeo de `/avanzado` con `kind_of`.

CA-RT-24 y CS-RT-25: con `kind_of == "fund"` se responde `NOT_APPLICABLE_MSG` DESPUES del
limitador existente (mismo consumo de hoy) y ANTES de cualquier peticion a Finnhub, FMP, SEC
o Gemini. Con `resolver=None` (o empresa/unknown) nada cambia. Sin red real: un `Dispatcher`
unico por host con contador; datos sinteticos.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from investbot import advanced_command, ai_rewrite, gemini_client, query_handler

from .rt_helpers import FH_HOST, FUNDS_PATH, SEC_HOST
from .test_rt_ficha_handler import FW, PROFILE
from .test_rt_handler_flujo import CHAT, conn_factory, seed_both  # noqa: F401
from .test_rt_handler_flujo import _reset  # noqa: F401  (autouse: limpia cachés SEC)


def build(conn_factory, **kw):
    w = FW(conn_factory, **kw)
    w.avanzado = advanced_command.build_advanced_command_handler(w.clients, w.limiter).callback
    return w


async def run(w, args=("SMH",), chat_id=CHAT):
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=chat_id, type="private"),
    )
    await w.avanzado(update, SimpleNamespace(args=list(args)))
    return [c.args[0] for c in update.message.reply_text.await_args_list]


def spy_kind_of(w, monkeypatch):
    calls = []
    original = w.clients.resolver.kind_of

    async def spy(symbol):
        calls.append(symbol)
        return await original(symbol)

    monkeypatch.setattr(w.clients.resolver, "kind_of", spy)
    return calls


@pytest.mark.parametrize("market", ["on", "off"])
async def test_rt_ca24_avanzado_de_fondo_responde_no_aplica_sin_ninguna_peticion(
    conn_factory, monkeypatch, market
):
    seed_both(funds=("SMH",))
    w = build(conn_factory, market=market)
    boom = AsyncMock(side_effect=AssertionError("Gemini no debe llamarse"))
    monkeypatch.setattr(ai_rewrite, "rewrite_parts", boom)
    monkeypatch.setattr(gemini_client, "generate_text", boom)
    replies = await run(w)
    assert replies == [advanced_command.NOT_APPLICABLE_MSG]
    assert w.disp.requests == []
    boom.assert_not_awaited()


async def test_rt_ca24_con_resolver_none_avanzado_sigue_pidiendo_datos_como_hoy(conn_factory):
    seed_both(funds=("SMH",))
    w = build(conn_factory, resolver="none")
    replies = await run(w)
    assert len(replies) == 1
    assert w.n(FH_HOST, PROFILE) >= 1  # el flujo de siempre consulta el perfil
    assert w.n(SEC_HOST, FUNDS_PATH) == 0


@pytest.mark.parametrize("ticker", ["AAPL", "ZZZZ"], ids=["empresa", "unknown"])
async def test_rt_ca24_empresa_y_unknown_siguen_el_flujo_normal(conn_factory, monkeypatch, ticker):
    seed_both(funds=("SMH",))
    w = build(conn_factory)
    calls = spy_kind_of(w, monkeypatch)
    replies = await run(w, (ticker,))
    assert calls == [ticker]
    assert len(replies) == 1
    assert w.n(FH_HOST, PROFILE) >= 1


async def test_rt_cs25_el_fondo_se_rechaza_despues_del_limitador_con_el_mismo_consumo(
    conn_factory, monkeypatch
):
    seed_both(funds=("SMH",))
    w = build(conn_factory)
    calls = spy_kind_of(w, monkeypatch)
    await run(w)
    # Mismo consumo que hoy: exactamente 1 token del limitador por mensaje.
    assert w.limiter.calls == [str(CHAT)]
    assert calls == ["SMH"]
    sin_resolver = build(conn_factory, resolver="none")
    await run(sin_resolver)
    assert sin_resolver.limiter.calls == w.limiter.calls


async def test_rt_cs25_con_el_limitador_agotado_ni_siquiera_se_consulta_kind_of(
    conn_factory, monkeypatch
):
    from .test_rt_handler_flujo import Limiter

    seed_both(funds=("SMH",))
    w = build(conn_factory, limiter=Limiter(allow=False))
    calls = spy_kind_of(w, monkeypatch)
    replies = await run(w)
    assert replies == [query_handler.RATE_LIMITED_MSG]
    assert calls == [] and w.disp.requests == []
    assert w.limiter.calls == [str(CHAT)]
