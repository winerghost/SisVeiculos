"""Contrato do adaptador OpenRouteService, com transporte falso (sem rede)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from app.mapa.provedores import (
    MAX_BYTES_RESPOSTA,
    MAX_ROTULO,
    Endereco,
    ErroProvedorMapa,
    Lugar,
    Ponto,
    ProvedorOpenRouteService,
    Rota,
    cabecalho_autorizacao,
    criar_provedor_mapa,
    geometria_valida,
    limpar_rotulo,
    tem_coordenadas,
)
from tests.fakes_mapa import GEOMETRIA

CHAVE = "chave-falsa-de-teste-0123456789"
A, B = Ponto(-10.18412, -48.33371), Ponto(-10.24915, -48.32428)
Handler = Callable[[httpx.Request], httpx.Response]


def provedor(handler: Handler, foco: Ponto | None = None) -> ProvedorOpenRouteService:
    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    return ProvedorOpenRouteService(CHAVE, foco, cliente)


def _feature(lon: Any, lat: Any, rotulo: Any) -> dict[str, Any]:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"label": rotulo},
    }


def _corpo_rota(**sobre: Any) -> dict[str, Any]:
    rota = {"summary": {"distance": 12345.6, "duration": 1500.4}, "geometry": GEOMETRIA}
    return {"routes": [{**rota, **sobre}]}


def _tipo(fn: Callable[[], Any]) -> str:
    with pytest.raises(ErroProvedorMapa) as e:
        fn()
    assert str(e.value) == e.value.tipo  # nenhuma mensagem do provedor
    return e.value.tipo


# ------------------------------------------------------------------ requisições
def test_busca_contrato() -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"features": [_feature(-48.33, -10.18, "Fórum")]})

    itens = provedor(h, Ponto(-10.2, -48.3)).buscar("forum", limite=5, prazo=5)
    assert itens == (Lugar("Fórum", Ponto(-10.18, -48.33)),)
    req = vistos[0]
    assert req.method == "GET"
    assert str(req.url.copy_with(query=None)) == "https://api.heigit.org/pelias/v1/search"
    assert dict(req.url.params) == {
        "text": "forum",
        "boundary.country": "BR",
        "size": "5",
        "focus.point.lat": "-10.2",
        "focus.point.lon": "-48.3",
    }
    assert req.headers["Authorization"] == CHAVE and CHAVE not in str(req.url)


def test_foco_da_consulta_vale_sobre_a_sede() -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"features": []})

    p = provedor(h, Ponto(-10.2, -48.3))
    p.buscar("forum", limite=5, prazo=5, foco=Ponto(-15.79, -47.88))
    assert vistos[0].url.params["focus.point.lat"] == "-15.79"
    assert vistos[0].url.params["focus.point.lon"] == "-47.88"


def test_busca_sem_sede_nao_manda_foco() -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"features": []})

    assert provedor(h).buscar("forum", limite=5, prazo=5) == ()
    assert not any(k.startswith("focus") for k in vistos[0].url.params)


def test_reverso_contrato() -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        props = {"street": "Rua X", "neighbourhood": "Centro", "locality": "Palmas"}
        return httpx.Response(200, json={"features": [{"properties": props}]})

    assert provedor(h).reverter(A, prazo=5) == Endereco("Rua X", "Centro", "Palmas")
    req = vistos[0]
    assert str(req.url.copy_with(query=None)) == "https://api.heigit.org/pelias/v1/reverse"
    assert dict(req.url.params) == {
        "point.lat": "-10.18412",
        "point.lon": "-48.33371",
        "boundary.country": "BR",
        "size": "1",
    }
    assert req.headers["Authorization"] == CHAVE and CHAVE not in str(req.url)


@pytest.mark.parametrize(
    "itens",
    [
        [],
        [None],
        [{"properties": None}],
        [{"properties": {"label": "Rua X, 12", "name": "Padaria", "housenumber": "12"}}],
    ],
)
def test_reverso_sem_endereco(itens: list[Any]) -> None:
    p = provedor(lambda _r: httpx.Response(200, json={"features": itens}))
    assert p.reverter(A, prazo=5) is None


@pytest.mark.parametrize(
    ("props", "esperado"),
    [
        (  # número do imóvel fora; o da quadra faz parte do nome
            {
                "layer": "address",
                "name": "Quadra 104 Sul Alameda 2 17",
                "label": "Quadra 104 Sul Alameda 2 17, Palmas, TO, Brasil",
                "housenumber": "17",
                "street": "Quadra 104 Sul Alameda 2",
                "locality": "Palmas",
            },
            Endereco("Quadra 104 Sul Alameda 2", None, "Palmas"),
        ),
        (  # estabelecimento: o nome nunca sai
            {"layer": "venue", "name": "Clínica Z", "neighbourhood": "104 Sul", "county": "Palmas"},
            Endereco(None, "104 Sul", "Palmas"),
        ),
        (
            {"layer": "street", "name": "Avenida NS 2", "borough": "Sul", "localadmin": "Palmas"},
            Endereco("Avenida NS 2", "Sul", "Palmas"),
        ),
        (
            {"street": 5, "neighbourhood": "<b>", "locality": " Palmas\n"},
            Endereco(None, "b", "Palmas"),
        ),
    ],
)
def test_reverso_so_campos_estruturados(props: dict[str, Any], esperado: Endereco) -> None:
    p = provedor(lambda _r: httpx.Response(200, json={"features": [{"properties": props}]}))
    assert p.reverter(A, prazo=5) == esperado
    assert "Palmas" not in repr(esperado)


@pytest.mark.parametrize(
    ("texto", "ok"),
    [
        ("-10.18412, -48.33371", True),
        ("Casa 10,184 48,333", True),
        ("10.184/48.333", True),
        ("10° 11' S", True),
        ("lat -10.18412 lon -48.33371", True),
        ("10.184S48.333W", True),
        ("10,18412 e depois, bem longe, 48,33371", True),
        ("10.184\n48.333", True),
        ("−10.18412 −48.33371", True),
        ("−10.18412−48.33371", True),
        ("10.18°", True),
        ("10,18412 º S", True),
        ("10.18 Graus", True),
        ("https://exemplo.test/x", True),
        ("HTTP://exemplo.test", True),
        ("www.exemplo.test", True),
        ("maps.app.goo.gl/AbC", True),
        ("google.com.br/maps?q=1", True),
        ("geo:-10,-48", True),
        ("Quadra 104 Sul, Alameda 5, Lote 12", False),
        ("Quadra 104 Sul, Av. JK, 1500", False),
        ("BR-153, km 10.5", False),
        ("km 12,5 da TO-050", False),
        ("km 12,5 a km 18,75 da TO-050", False),
        ("Avenida Teotônio Segurado, 1.500", False),
        ("CEP 77006-020, Palmas – TO", False),
        ("CNPJ 12.345.678/0001-90", False),
        ("Bloco B, 2º andar, sala 10", False),
        ("Sec.Fazenda/TO, Av.JK/Centro", False),
    ],
)
def test_padrao_de_coordenadas(texto: str, ok: bool) -> None:
    assert tem_coordenadas(texto) is ok


def test_rotulo_normaliza_o_menos_unicode_e_mantem_o_travessao() -> None:
    assert limpar_rotulo("Lote −5 － A – TO") == "Lote -5 - A – TO"


def test_rota_contrato_lon_lat() -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json=_corpo_rota())

    assert provedor(h).rota(A, B, prazo=8) == Rota(12346, 1500, GEOMETRIA)
    req = vistos[0]
    assert req.method == "POST"
    assert str(req.url) == "https://api.heigit.org/openrouteservice/v2/directions/driving-car"
    assert json.loads(req.content) == {
        "coordinates": [[-48.33371, -10.18412], [-48.32428, -10.24915]],
        "instructions": False,
        "elevation": False,
        "units": "m",
    }
    assert req.headers["Authorization"] == CHAVE
    assert req.headers["Accept-Encoding"] == "identity"


def test_cabecalho_isolado_e_repr_sem_chave() -> None:
    assert cabecalho_autorizacao(CHAVE) == {"Authorization": CHAVE}
    assert CHAVE not in repr(ProvedorOpenRouteService(CHAVE))
    assert "48.33" not in repr(A) and GEOMETRIA not in repr(Rota(1, 1, GEOMETRIA))


def test_cliente_padrao_sem_redirect_nem_proxy_do_ambiente(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    capturado: dict[str, Any] = {}
    original = httpx.Client

    def espiao(**kw: Any) -> httpx.Client:
        capturado.update(kw)
        return original(**kw)

    monkeypatch.setattr("app.mapa.provedores.httpx.Client", espiao)
    criar_provedor_mapa("openrouteservice", CHAVE)
    assert capturado == {"follow_redirects": False, "trust_env": False}


@pytest.mark.parametrize("nome", ["", "outro", "https://mau.exemplo"])
def test_provedor_fora_da_allowlist(nome: str) -> None:
    with pytest.raises(ValueError):
        criar_provedor_mapa(nome, CHAVE)


# ------------------------------------------------------------------ falhas
@pytest.mark.parametrize(
    ("status", "tipo"),
    [
        (401, "auth"),
        (403, "auth"),
        (429, "limite"),
        (301, "status"),
        (302, "status"),
        (400, "recusada"),
        (404, "recusada"),
        (422, "recusada"),
        (410, "status"),
        (500, "http"),
        (503, "http"),
    ],
)
def test_status_vira_tipo_fixo(status: int, tipo: str) -> None:
    vistos: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(
            status, json={"error": "ECO"}, headers={"Location": "https://mau.exemplo/"}
        )

    p = provedor(h)
    assert _tipo(lambda: p.buscar("forum", limite=5, prazo=5)) == tipo
    assert _tipo(lambda: p.reverter(A, prazo=5)) == tipo
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == tipo
    assert {r.url.host for r in vistos} == {"api.heigit.org"} and len(vistos) == 3


@pytest.mark.parametrize(
    ("status", "codigo", "tipo"),
    [
        (404, 2009, "sem_rota"),
        (404, 2010, "sem_rota"),
        (400, 2004, "sem_rota"),
        (400, 2003, "recusada"),
        (404, None, "recusada"),
        (422, 2009, "recusada"),
    ],
)
def test_sem_rota_so_com_codigo_conhecido(status: int, codigo: Any, tipo: str) -> None:
    corpo = {"error": {"code": codigo, "message": "ECO"}}
    p = provedor(lambda _r: httpx.Response(status, json=corpo))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == tipo


@pytest.mark.parametrize(
    "bruto",
    [b"nao e json", b"[]", b" " * (MAX_BYTES_RESPOSTA + 1)],
    ids=["texto", "lista", "enorme"],
)
def test_corpo_de_erro_ilegivel_e_recusada(bruto: bytes) -> None:
    p = provedor(lambda _r: httpx.Response(400, content=bruto))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == "recusada"


@pytest.mark.parametrize(
    "sobre",
    [
        {"summary": {}},
        {"summary": {"distance": 0, "duration": 0}},
        {"summary": {"distance": 0.3, "duration": 1}},
        {"summary": {"distance": 0}, "geometry": ""},
    ],
)
def test_resumo_vazio_ou_distancia_zero_e_sem_rota(sobre: dict[str, Any]) -> None:
    p = provedor(lambda _r: httpx.Response(200, json=_corpo_rota(**sobre)))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == "sem_rota"


def test_timeout_de_conexao_curto() -> None:
    vistos: list[Any] = []

    def h(req: httpx.Request) -> httpx.Response:
        vistos.append(req.extensions["timeout"])
        return httpx.Response(200, json=_corpo_rota())

    provedor(h).rota(A, B, prazo=8)
    assert vistos == [{"connect": 2.0, "read": 8, "write": 8, "pool": 8}]


@pytest.mark.parametrize(
    ("erro", "tipo"),
    [(httpx.ReadTimeout("ECO"), "timeout"), (httpx.ConnectError("ECO"), "rede")],
)
def test_rede_e_timeout(erro: Exception, tipo: str) -> None:
    def h(_r: httpx.Request) -> httpx.Response:
        raise erro

    assert _tipo(lambda: provedor(h).rota(A, B, prazo=8)) == tipo


@pytest.mark.parametrize(
    "bruto",
    [
        b"nao e json",
        b"[]",
        b"null",
        b"\xff\xfe\x00",
        b'{"features": "x"}',
        b'{"features": NaN}',
        b"[" * 100_000,
    ],
    ids=["texto", "lista", "nulo", "utf8", "features", "nan", "aninhado"],
)
def test_json_ruim(bruto: bytes) -> None:
    p = provedor(lambda _r: httpx.Response(200, content=bruto))
    assert _tipo(lambda: p.buscar("forum", limite=5, prazo=5)) == "formato"


def test_resposta_grande_para_de_ler() -> None:
    lidos = 0

    def corpo() -> Iterator[bytes]:
        nonlocal lidos
        for _ in range(100):
            lidos += 1
            yield b" " * 65_536

    p = provedor(lambda _r: httpx.Response(200, content=corpo()))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == "formato"
    assert lidos <= MAX_BYTES_RESPOSTA // 65_536 + 2


def test_resposta_comprimida_recusada() -> None:
    def h(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([b"x"]), headers={"Content-Encoding": "gzip"})

    assert _tipo(lambda: provedor(h).rota(A, B, prazo=8)) == "formato"


@pytest.mark.parametrize(
    "corpo",
    [
        {},
        {"routes": []},
        {"routes": {}},
        {"routes": [None]},
        _corpo_rota(summary=None),
        _corpo_rota(summary={"duration": 1}),
        _corpo_rota(summary={"distance": -1, "duration": 1}),
        _corpo_rota(summary={"distance": 1e9, "duration": 1}),
        _corpo_rota(summary={"distance": "1", "duration": 1}),
        _corpo_rota(summary={"distance": True, "duration": 1}),
        _corpo_rota(summary={"distance": 1, "duration": 1e9}),
        _corpo_rota(summary={"distance": 10**400, "duration": 1}),
        _corpo_rota(geometry=None),
        _corpo_rota(geometry=""),
        _corpo_rota(geometry="<script>"),
        _corpo_rota(geometry=[[1, 2]]),
    ],
)
def test_rota_com_resposta_invalida(corpo: Any) -> None:
    bruto = json.dumps(corpo).encode()
    p = provedor(lambda _r: httpx.Response(200, content=bruto))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == "formato"


def test_numero_infinito_recusado() -> None:
    bruto = b'{"routes":[{"summary":{"distance":1e999,"duration":1},"geometry":"x"}]}'
    p = provedor(lambda _r: httpx.Response(200, content=bruto))
    assert _tipo(lambda: p.rota(A, B, prazo=8)) == "formato"


def test_itens_invalidos_descartados_e_rotulos_limpos() -> None:
    itens = [
        _feature(200, -10, "fora da faixa"),
        _feature("x", -10, "texto"),
        _feature(-48, -10, 5),
        _feature(-48, -10, " ‮\u0000 "),
        {"geometry": None},
        None,
        _feature(-48, -10, " <b>Rua\n A</b>‮\u0007 "),
        _feature(-48, -10, "x" * 1000),
    ]
    p = provedor(lambda _r: httpx.Response(200, json={"features": itens}))
    lugares = p.buscar("forum", limite=5, prazo=5)
    assert [x.rotulo for x in lugares] == ["bRua A/b", "x" * MAX_ROTULO]


def test_busca_respeita_o_limite_de_itens() -> None:
    itens = [_feature(-48, -10, f"Rua {i}") for i in range(40)]
    p = provedor(lambda _r: httpx.Response(200, json={"features": itens}))
    assert len(p.buscar("forum", limite=5, prazo=5)) == 5


@pytest.mark.parametrize(
    ("geometria", "ok"),
    [
        (GEOMETRIA, True),
        (GEOMETRIA[:-1], False),  # último número incompleto
        ("_p~iF~ps|U", False),  # um ponto só
        ("????", True),  # dois pontos (0,0)
        ("???", False),  # número ímpar de coordenadas
        ("~" * 50, False),
        (" ???", False),
        ("é???", False),
        ("?" * 100_002, False),
    ],
    ids=[
        "valida",
        "incompleta",
        "um-ponto",
        "dois-zeros",
        "impar",
        "tis",
        "espaco",
        "acento",
        "enorme",
    ],
)
def test_geometria(geometria: str, ok: bool) -> None:
    assert geometria_valida(geometria) is ok


def test_nada_vai_ao_log(caplog) -> None:  # type: ignore[no-untyped-def]
    def h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="ECO " + str(req.url))

    with caplog.at_level(logging.DEBUG):
        p = provedor(h)
        _tipo(lambda: p.buscar("termosecreto", limite=5, prazo=5))
        _tipo(lambda: p.reverter(A, prazo=5))
        _tipo(lambda: p.rota(A, B, prazo=8))
    for proibido in ("termosecreto", "10.18", "48.33", CHAVE, "ECO"):
        assert proibido not in caplog.text
