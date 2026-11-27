"""R3b de SDD_resolver_ticker_gratuito.md: cableado de `bot.build_application`
(CA-RT-20) y kill-switch `INVESTBOT_FINNHUB_SEARCH` (CS-RT-17, C-4: falla cerrado).

Sin red real; keys y User-Agent sinteticos (con un marcador para detectar fugas en `repr`).
"""

from __future__ import annotations

import logging

import pytest

from investbot import bot, query_handler
from investbot import symbol_resolver as sr

KEY = "CANARY-RT-WIRING-KEY-0123456789"
FMP_KEY = "CANARY-RT-WIRING-FMP-0123456789"
UA = "InvestBotCanary canary-rt@example.com"
ENV = "INVESTBOT_FINNHUB_SEARCH"

# `build_application` dispara un PTBUserWarning ya existente de `onboarding.py`
# (ConversationHandler); no es de esta spec y `-W error` lo volveria un error.
pytestmark = pytest.mark.filterwarnings("ignore::telegram.warnings.PTBUserWarning")


def build(tmp_path, monkeypatch, *, finnhub=KEY, ua=UA):
    seen = {}
    original = query_handler.build_query_handlers

    def spy(get_conn, clients, *args, **kwargs):
        seen["clients"] = clients
        return original(get_conn, clients, *args, **kwargs)

    monkeypatch.setattr(bot.query_handler, "build_query_handlers", spy)
    bot.build_application(
        telegram_token="123456:dummy-token-for-tests",
        allowed_chat_ids=frozenset({12345}),
        db_path=str(tmp_path / "w.db"),
        fmp_api_key=FMP_KEY,
        fred_api_key="test-fred-key",
        finnhub_api_key=finnhub,
        sec_edgar_user_agent=ua,
    )
    return seen["clients"]


def test_rt_ca20_con_key_y_ua_construye_el_resolver_completo_sin_filtrar_secretos(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(ENV, raising=False)
    clients = build(tmp_path, monkeypatch)
    resolver = clients.resolver
    assert isinstance(resolver, sr.SymbolResolver)
    assert resolver._finnhub_on and resolver._sec_on
    assert resolver._finnhub_http is clients.finnhub_http and resolver._sec_http is clients.sec_edgar_http
    assert resolver._fmp_http is clients.fmp_http
    for text in (repr(resolver), repr(clients), str(resolver)):
        for secret in (KEY, FMP_KEY, UA, "canary-rt", "CANARY"):
            assert secret not in text
    assert repr(resolver) == "SymbolResolver(sec=True, finnhub_search=True)"


@pytest.mark.parametrize(
    "kw, sec, finnhub",
    [
        ({"finnhub": None}, True, False),
        ({"ua": None}, False, True),
        ({"finnhub": None, "ua": None}, False, False),
    ],
)
def test_rt_ca20_sin_key_o_sin_ua_el_resolver_omite_ese_proveedor(
    tmp_path, monkeypatch, kw, sec, finnhub
):
    monkeypatch.delenv(ENV, raising=False)
    resolver = build(tmp_path, monkeypatch, **kw).resolver
    assert isinstance(resolver, sr.SymbolResolver)
    assert (resolver._sec_on, resolver._finnhub_on) == (sec, finnhub)
    if not finnhub:
        assert resolver._finnhub_http is None and resolver._finnhub_api_key is None
    if not sec:
        assert resolver._sec_http is None and resolver._sec_user_agent is None
    assert KEY not in repr(resolver) and UA not in repr(resolver)


def test_rt_ca20_clients_resolver_default_none_y_fuera_del_repr():
    import httpx

    http = httpx.AsyncClient()
    clients = query_handler.Clients(
        fmp_http=http, fred_http=http, treasury_gov_http=http, fmp_api_key="k", fred_api_key=None
    )
    assert clients.resolver is None and "resolver" not in repr(clients)
    clients = query_handler.Clients(
        fmp_http=http, fred_http=http, treasury_gov_http=http, fmp_api_key="k", fred_api_key=None,
        resolver=sr.SymbolResolver(fmp_http=http, fmp_api_key="k"),
    )
    assert "SymbolResolver" not in repr(clients)


# valor -> (busqueda activa, warning emitido)
SWITCH_CASES = {
    "OFF": (False, False),
    "off": (False, False),
    " off ": (False, False),
    "0": (False, True),
    "false": (False, True),
    "no": (False, True),
    "of": (False, True),
    "offf": (False, True),
    "disabled": (False, True),
    "on ": (True, False),
    "": (True, False),
    "ON": (True, False),
    " On\t": (True, False),
}


@pytest.mark.parametrize("value", list(SWITCH_CASES))
def test_rt_cs17_el_kill_switch_falla_cerrado(tmp_path, monkeypatch, caplog, value):
    monkeypatch.setenv(ENV, value)
    enabled, warned = SWITCH_CASES[value]
    with caplog.at_level(logging.DEBUG):
        resolver = build(tmp_path, monkeypatch).resolver
    assert resolver._finnhub_on is enabled
    assert bool(resolver._finnhub_on) == enabled and f"finnhub_search={enabled}" in repr(resolver)
    records = [r for r in caplog.records if ENV in r.getMessage()]
    assert len(records) == (1 if warned else 0)
    for r in records:
        assert r.levelno == logging.WARNING
        assert value.strip() == "" or f"'{value}'" not in r.getMessage()
        assert r.getMessage() == bot_warning_text()


def bot_warning_text() -> str:
    return (
        "INVESTBOT_FINNHUB_SEARCH con un valor no reconocido: la búsqueda de "
        "Finnhub queda desactivada (usá vacío/on para activarla u off para apagarla)."
    )


def test_rt_cs17_ausente_activa_y_el_warning_nunca_incluye_el_valor(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv(ENV, raising=False)
    with caplog.at_level(logging.DEBUG):
        assert build(tmp_path, monkeypatch).resolver._finnhub_on is True
    assert not [r for r in caplog.records if ENV in r.getMessage()]
    marker = "zqvalorsecreto9"
    monkeypatch.setenv(ENV, marker)
    with caplog.at_level(logging.DEBUG):
        assert build(tmp_path, monkeypatch).resolver._finnhub_on is False
    assert marker not in caplog.text
    assert sum(ENV in r.getMessage() for r in caplog.records) == 1


def test_rt_cs17_sin_key_valida_la_busqueda_no_se_activa_aunque_el_switch_diga_on(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(ENV, "on")
    assert build(tmp_path, monkeypatch, finnhub=None).resolver._finnhub_on is False
