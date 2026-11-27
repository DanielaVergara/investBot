"""S5 de SDD_sin_parte_gratuita_iter2.md: /avanzado con subclases de FMPError (CA-SB-19),
cierre final de CS-SB-6 en /avanzado, y cobertura de las líneas 532-533 de query_handler.py
(abort_reason='sin_estados' cuando quote+profile están presentes pero estados financieros
vacíos).

CA-SB-19: /avanzado con FMPSymbolPremiumError / FMPQuotaError -> ADV_NO_FMP_COVERAGE_MSG;
errores genéricos siguen con str(exc); NOT_FOUND_MSG / NOT_APPLICABLE_MSG siguen como HEAD.
CS-SB-6 (final): str(exc) de las subclases no llega al usuario en /avanzado.

Sin red real (MockTransport); datos 100 % sintéticos. Escapes Unicode como \\uXXXX.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from investbot import advanced_command, fmp_client, query_handler
from investbot.basic_card import ADV_NO_FMP_COVERAGE_MSG

TICKER = "ZZSB"


class _FakeRateLimiter:
    """Limitador de tasa que siempre permite."""

    def allow(self, key: str) -> bool:
        return True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_clients_raises(raise_exc):
    """Clients cuyo transporte FMP lanza *raise_exc* en la primera petición."""
    def handler(request: httpx.Request) -> httpx.Response:
        raise raise_exc

    fmp = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    empty = httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
    return query_handler.Clients(
        fmp_http=fmp,
        fred_http=httpx.AsyncClient(transport=empty),
        treasury_gov_http=httpx.AsyncClient(transport=empty),
        fmp_api_key="test-key",
        fred_api_key="test-key",
    )


def _make_clients_route(handler_fn):
    """Clients con un transporte FMP que llama a *handler_fn*(request)."""
    fmp = httpx.AsyncClient(transport=httpx.MockTransport(handler_fn))
    return query_handler.Clients(
        fmp_http=fmp,
        fred_http=fmp,
        treasury_gov_http=fmp,
        fmp_api_key="test-key",
        fred_api_key="test-key",
    )


async def _run_avanzado(clients, ticker=TICKER):
    """Lanza el handler de /avanzado y devuelve la lista de respuestas al usuario."""
    callback = advanced_command.build_advanced_command_handler(
        clients, _FakeRateLimiter()
    ).callback
    update = SimpleNamespace(
        message=SimpleNamespace(reply_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=42, type="private"),
    )
    await callback(update, SimpleNamespace(args=[ticker]))
    return [c.args[0] for c in update.message.reply_text.await_args_list]


# ---------------------------------------------------------------------------
# CA-SB-19: FMPSymbolPremiumError / FMPQuotaError -> ADV_NO_FMP_COVERAGE_MSG
# ---------------------------------------------------------------------------


async def test_sb_ca19_premium_envia_adv_no_fmp_coverage_msg():
    """/avanzado con FMPSymbolPremiumError -> ADV_NO_FMP_COVERAGE_MSG con ticker."""
    # Arrange
    clients = _make_clients_raises(fmp_client.FMPSymbolPremiumError("premium sintetico"))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert len(replies) == 1
    assert replies[0] == ADV_NO_FMP_COVERAGE_MSG.format(ticker=TICKER)


async def test_sb_ca19_quota_envia_adv_no_fmp_coverage_msg():
    """/avanzado con FMPQuotaError -> ADV_NO_FMP_COVERAGE_MSG con ticker."""
    # Arrange
    clients = _make_clients_raises(fmp_client.FMPQuotaError("cupo sintetico"))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert len(replies) == 1
    assert replies[0] == ADV_NO_FMP_COVERAGE_MSG.format(ticker=TICKER)


async def test_sb_ca19_premium_sin_str_exc_en_respuesta():
    """/avanzado con FMPSymbolPremiumError: el str(exc) no llega al usuario."""
    # Arrange
    texto_secreto = "TEXTO_SECRETO_CA19_PREMIUM_XYZ"
    clients = _make_clients_raises(fmp_client.FMPSymbolPremiumError(texto_secreto))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert all(texto_secreto not in r for r in replies)


async def test_sb_ca19_quota_sin_str_exc_en_respuesta():
    """/avanzado con FMPQuotaError: el str(exc) no llega al usuario."""
    # Arrange
    texto_secreto = "TEXTO_SECRETO_CA19_QUOTA_XYZ"
    clients = _make_clients_raises(fmp_client.FMPQuotaError(texto_secreto))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert all(texto_secreto not in r for r in replies)


@pytest.mark.parametrize(
    "exc_msg",
    [
        "FMP respondio con un error (401). Intenta más tarde.",
        "La API key de FMP parece inválida o vencida. Revisa la configuración del bot.",
        "FMP respondio con un error (402). Intenta más tarde.",
        "No pude conectarme a FMP ahora mismo. Intenta más tarde.",
    ],
    ids=["401", "403str", "402generico", "timeout"],
)
async def test_sb_ca19_fmperror_generico_muestra_str_exc(exc_msg):
    """/avanzado con FMPError genérico (401/403/timeout/402-genérico) -> str(exc) llega
    al usuario (igual que HEAD, sin cambio de comportamiento)."""
    # Arrange
    clients = _make_clients_raises(fmp_client.FMPError(exc_msg))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert len(replies) == 1
    assert exc_msg in replies[0]


async def test_sb_ca19_not_found_sigue_respondiendo_not_found_msg():
    """/avanzado con perfil vacío -> NOT_FOUND_MSG (igual que HEAD, sin cambio)."""
    # Arrange: todas las llamadas FMP devuelven [] -> profile = None
    clients = _make_clients_route(lambda r: httpx.Response(200, json=[]))
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert len(replies) == 1
    assert replies[0] == advanced_command.NOT_FOUND_MSG


async def test_sb_ca19_etf_envia_not_applicable_msg():
    """/avanzado con perfil isEtf=True -> NOT_APPLICABLE_MSG (igual que HEAD)."""
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "profile" in path:
            return httpx.Response(200, json=[{
                "symbol": TICKER,
                "isEtf": True,
                "isActivelyTrading": True,
                "companyName": "ETF Sintético",
            }])
        return httpx.Response(200, json=[])

    clients = _make_clients_route(handler)
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert len(replies) == 1
    assert replies[0] == advanced_command.NOT_APPLICABLE_MSG


async def test_sb_ca19_fetch_analyze_parts_anota_sin_estados_con_quote_ok():
    """Líneas 532-533 de query_handler.py: cuando quote+profile son válidos pero los
    estados financieros (income/balance/cashflow) vienen vacíos, el sink registra
    abort_reason='sin_estados' y fallback_codes como tuple.

    CA-SB-19: la ruta de aborto por sin_estados en fetch_and_analyze_parts queda anotada
    en el _AnalysisSink para que T2 pueda mostrar la ficha básica.
    """
    # Arrange: profile + quote válidos, todos los estados financieros vacíos
    def fmp_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "profile" in path or "quote" in path:
            return httpx.Response(200, json=[{
                "symbol": TICKER,
                "price": 100.0,
                "companyName": "Empresa Sintética SB",
                "sector": "Technology",
                "industry": "Software",
                "country": "US",
                "isEtf": False,
                "isFund": False,
                "isActivelyTrading": True,
                "marketCap": 1_000_000_000.0,
                "beta": 1.0,
                "lastDiv": 0.0,
                "currency": "USD",
            }])
        # income-statement, balance-sheet, cash-flow -> vacíos
        return httpx.Response(200, json=[])

    clients = _make_clients_route(fmp_handler)
    sink = query_handler._AnalysisSink()

    # Act
    result = await query_handler.fetch_and_analyze_parts(
        TICKER, clients, "conservador", explain_context_sink=sink
    )

    # Assert
    assert sink.market.get("abort_reason") == "sin_estados"
    assert isinstance(sink.market.get("fallback_codes"), tuple)
    assert len(result) == 1  # mensaje de no-suficientes-datos


# ---------------------------------------------------------------------------
# CS-SB-6 final: str(exc) de las subclases no llega al usuario en /avanzado
# (con parche explícito del str para verificar la separación de capas)
# ---------------------------------------------------------------------------


async def test_sb_cs6_avanzado_str_parchado_de_subclase_no_llega_al_usuario(monkeypatch):
    """CS-SB-6 final: aunque str(FMPSymbolPremiumError) sea un centinela arbitrario,
    ese centinela no aparece en la respuesta al usuario (el handler usa el mensaje
    ADV_NO_FMP_COVERAGE_MSG, no str(exc))."""
    # Arrange
    centinela = "CENTINELA_SECRETO_CS6_FINAL_NO_LLEGA_XYZ"
    exc = fmp_client.FMPSymbolPremiumError("original")

    # Parche: __str__ devuelve el centinela en lugar del mensaje real
    monkeypatch.setattr(type(exc), "__str__", lambda self: centinela)

    clients = _make_clients_raises(exc)
    # Act
    replies = await _run_avanzado(clients)
    # Assert
    assert centinela not in " ".join(replies)
    assert replies[0] == ADV_NO_FMP_COVERAGE_MSG.format(ticker=TICKER)
