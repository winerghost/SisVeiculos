"""Trajeto no mapa na requisição: criação, detalhe, anti-IDOR, webhook e repositório (sem rede)."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.errors import RecursoDesligado, VeiculoOcupado
from app.mapa.central import CIRCUITO_FALHAS, CentralMapa, MapaIndisponivel
from app.mapa.provedores import Endereco, ErroProvedorMapa, Ponto, Rota
from app.repositorios.supabase_repo import (
    CAMPOS_REQ_RPC,
    CAMPOS_TRAJETO,
    CAMPOS_TRAJETO_RESUMO,
    SupabaseRepositorio,
)
from app.services.mapa import (
    MSG_DESCREVER,
    MSG_ESCOLHER,
    MSG_TRAJETO_COORDENADAS,
    ROTULO_SEM_ENDERECO,
    ServicoMapa,
    montar_texto_trajeto,
)
from app.services.relatorios import ACOES_AUDITORIA
from app.services.requisicoes import CATEGORIA_ACAO, ServicoRequisicoes
from app.services.validacao import MAX_TRAJETO
from tests.fakes_admin import erro_db
from tests.fakes_mapa import GEOMETRIA, ProvedorMapaFalso
from tests.horarios import hora_saida_futura
from tests.test_notificacoes import Gravador, montar_app
from tests.test_requisicoes import SemPreChecagem, acao, corpo, criar

ACAO = "ver_trajeto_mapa"
EXATA = Ponto(-10.18412, -48.33371)
APROXIMADA = Ponto(-10.184, -48.334)
DESTINO = Ponto(-10.249153, -48.324281)
MAPA: dict[str, Any] = {
    "origem": {
        "rotulo": "Minha casa, 123",
        "latitude": EXATA.latitude,
        "longitude": EXATA.longitude,
    },
    "destino": {
        "rotulo": "  Fórum\n de <b>Palmas ",
        "latitude": DESTINO.latitude,
        "longitude": DESTINO.longitude,
    },
}
ORIGEM = "Alameda 5, Quadra 103 Sul, Palmas"
TEXTO = f"{ORIGEM} → Fórum de bPalmas (12,3 km, ~25 min)"
DIGITADO = "Trajeto digitado"


def mapa(papel: str, **sobre: Any) -> dict[str, Any]:
    return {**MAPA, papel: {**MAPA[papel], **sobre}}


@pytest.fixture
def prov(app, repo) -> ProvedorMapaFalso:  # type: ignore[no-untyped-def]
    p = ProvedorMapaFalso()
    app.extensions["sisveiculos"].mapa = CentralMapa(p)
    repo.config = replace(repo.config, trajeto_mapa=True)
    return p


def _erro(r) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    return r.get_json()["erro"]


def _detalhe(client, auth, perfil, rid):  # type: ignore[no-untyped-def]
    return client.get(f"/api/requisicoes/{rid}/trajeto-mapa", headers=auth(perfil.id))


def _ver(client, auth, perfil, rid):  # type: ignore[no-untyped-def]
    return client.get(f"/api/requisicoes/{rid}", headers=auth(perfil.id)).get_json()


# ------------------------------------------------------------------ criação
def test_ligada_grava_rota_do_servidor_e_ignora_o_texto(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j["trajeto"] == TEXTO and ACAO in j["acoes_permitidas"]
    assert ACAO in j["grupos_acao"]["consultar"] and CATEGORIA_ACAO[ACAO] == "consultar"
    assert repo.trajetos[j["id"]] == {
        "origem_rotulo": ORIGEM,
        "origem_latitude": -10.184,
        "origem_longitude": -48.334,
        "destino_rotulo": "Fórum de bPalmas",
        "destino_latitude": DESTINO.latitude,
        "destino_longitude": DESTINO.longitude,
        "distancia_m": 12_345,
        "duracao_s": 1_500,
        "geometria": GEOMETRIA,
        "provedor": "falso",
    }
    ev = repo.eventos_de("trajeto_mapa_registrado")
    assert len(ev) == 1 and ev[0]["ator_id"] == c.sol.id
    assert ev[0]["detalhes"] == {"recurso": "trajeto_mapa"}


def test_origem_aproximada_antes_da_rota(client, auth, c, prov):  # type: ignore[no-untyped-def]
    assert criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).status_code == 201
    reverso, rota = prov.chamadas
    assert reverso[:2] == ("reverter", Ponto(-10.1841, -48.3337))  # 4 casas, nunca gravado
    assert rota[:3] == ("rota", APROXIMADA, Ponto(-10.24915, -48.32428))  # destino intacto


def test_resposta_e_listas_sem_dados_do_mapa(client, auth, c, prov):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    for url in (f"/api/requisicoes/{rid}", "/api/requisicoes"):
        texto = client.get(url, headers=auth(c.sol.id)).get_data(as_text=True)
        for proibido in ("-10.18", "-48.33", "geometria", "latitude", "_rotulo", "Minha casa"):
            assert proibido not in texto
    item = client.get("/api/requisicoes", headers=auth(c.sol.id)).get_json()["itens"][0]
    assert ACAO not in item["acoes_permitidas"]  # só no detalhe
    assert ACAO in _ver(client, auth, c.sol, rid)["acoes_permitidas"]


@pytest.mark.parametrize("lixo", [MAPA, "x", 5, [], {"distancia_m": 1}, None])
def test_desligada_ignora_o_mapa_e_exige_o_texto(client, auth, repo, c, prov, lixo):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=False)
    r = criar(client, auth, c.sol, c.veiculo, trajeto="", trajeto_mapa=lixo)
    assert r.status_code == 400 and "'trajeto' é obrigatório" in _erro(r)["mensagem"]
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=lixo)
    assert r.status_code == 201 and r.get_json()["trajeto"] == DIGITADO
    assert prov.chamadas == [] and repo.trajetos == {}


@pytest.mark.parametrize(
    "valor",
    [
        "x",
        [],
        {},
        {"origem": MAPA["origem"]},
        {**MAPA, "distancia_m": 1},
        {**MAPA, "duracao_s": 1},
        {**MAPA, "rota": GEOMETRIA},
        {**MAPA, "geometria": GEOMETRIA},
        mapa("destino", distancia_m=1),
        mapa("origem", latitude=91),
        mapa("origem", longitude="x"),
        mapa("destino", latitude=float("nan")),
        mapa("destino", rotulo=None),
        mapa("destino", rotulo=" \n<> "),
        mapa("destino", rotulo="x" * 151),
        mapa("destino", rotulo="-10.18412, -48.33371"),
        mapa("destino", rotulo="Casa 10° 11' 3\""),
        mapa("destino", rotulo="lat −10.18412 lon −48.33371"),
        mapa("destino", rotulo="10.18412°"),
        mapa("destino", rotulo="https://maps.app.goo.gl/x"),
        mapa("destino", latitude=EXATA.latitude, longitude=EXATA.longitude),
        mapa("destino", latitude=APROXIMADA.latitude, longitude=APROXIMADA.longitude),
        mapa("destino", latitude=-23.55, longitude=-46.63),
    ],
)
def test_mapa_invalido_400_sem_eco_nem_provedor(client, auth, repo, c, prov, valor):  # type: ignore[no-untyped-def]
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=valor)
    assert r.status_code == 400
    texto = r.get_data(as_text=True)
    assert "10.18" not in texto and "48.33" not in texto and "Minha casa" not in texto
    assert prov.chamadas == [] and repo.requisicoes == {}


def test_distancia_no_topo_do_corpo_recusada(client, auth, c, prov):  # type: ignore[no-untyped-def]
    r = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA, distancia_m=1)
    assert r.status_code == 400 and prov.chamadas == []


def test_rota_acima_do_limite_recusada(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    prov.resposta_rota = Rota(500_001, 1, GEOMETRIA)
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == 400 and _erro(r)["codigo"] == "distancia_maxima_excedida"
    assert repo.requisicoes == {}


def test_provedor_so_depois_de_campos_hora_veiculo_e_ocupacao(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    assert criar(client, auth, c.outro, c.veiculo, trajeto_mapa=MAPA).status_code == 201
    prov.chamadas.clear()
    inativo = repo.novo_veiculo(ativo=False)
    livre = repo.novo_veiculo()
    casos = [
        criar(client, auth, c.sol, livre, trajeto_mapa=MAPA, unidade="XX"),
        criar(client, auth, c.sol, livre, trajeto_mapa=MAPA, hora_saida="2020-01-01T10:00:00Z"),
        criar(client, auth, c.sol, inativo, trajeto_mapa=MAPA),
        criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA),
    ]
    assert [r.status_code for r in casos] == [400, 400, 409, 409]
    assert prov.chamadas == []


def test_limite_por_usuario_so_com_pontos_do_mapa(app, client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(d.config, mapa_limite_usuario_minuto=2)
    invalido = mapa("origem", latitude=91)
    codigos = [
        criar(client, auth, c.sol, c.veiculo, trajeto_mapa=invalido).status_code for _ in range(3)
    ]
    assert codigos == [400, 400, 429]
    assert criar(client, auth, c.outro, c.veiculo, trajeto_mapa=MAPA).status_code == 201
    repo.config = replace(repo.config, trajeto_mapa=False)
    assert criar(client, auth, c.sol, repo.novo_veiculo()).status_code == 201  # sem mapa: isento


# ------------------------------------------------------------------ D4: rótulo da origem
@pytest.mark.parametrize(
    ("endereco", "rotulo"),
    [
        (Endereco("Quadra 104 Sul Alameda 2", None, "Palmas"), "Quadra 104 Sul Alameda 2, Palmas"),
        (Endereco(None, None, "Palmas"), "Palmas"),
        (None, ROTULO_SEM_ENDERECO),
    ],
)
def test_rotulo_da_origem_e_do_servidor(client, auth, repo, c, prov, endereco, rotulo):  # type: ignore[no-untyped-def]
    prov.endereco = endereco
    j = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()
    assert repo.trajetos[j["id"]]["origem_rotulo"] == rotulo
    assert j["trajeto"].startswith(f"{rotulo} → ") and "Minha casa" not in j["trajeto"]


def test_origem_na_sede_usa_o_rotulo_da_sede_e_aproxima(app, client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(
        d.config,
        mapa_sede_rotulo="Sede da AGU",
        mapa_sede_lat=str(EXATA.latitude),
        mapa_sede_lon=str(EXATA.longitude),
    )
    j = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()
    linha = repo.trajetos[j["id"]]
    assert linha["origem_rotulo"] == "Sede da AGU"
    assert (linha["origem_latitude"], linha["origem_longitude"]) == (-10.184, -48.334)
    assert [x[0] for x in prov.chamadas] == ["rota"]


def test_texto_cabe_em_500_caracteres(client, auth, c, prov):  # type: ignore[no-untyped-def]
    prov.endereco = Endereco("r" * 150, "b" * 150, "c" * 150)
    valor = mapa("destino", rotulo="d" * 150)
    j = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=valor).get_json()
    assert len(j["trajeto"]) <= MAX_TRAJETO and j["trajeto"].endswith("(12,3 km, ~25 min)")
    longo = montar_texto_trajeto("o" * 400, "d" * 400, Rota(1, 1, GEOMETRIA))
    assert len(longo) == MAX_TRAJETO == 500


# ------------------------------------------------------------------ D2: mapa indisponível
def _preparar(app, prov, motivo: str) -> None:  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    if motivo == "nao_configurado":
        d.mapa = CentralMapa(None)
    elif motivo == "teto":
        d.mapa = CentralMapa(prov, tetos={"rota": 0})
    elif motivo == "disjuntor":
        prov.erro = ErroProvedorMapa("http")
        for i in range(CIRCUITO_FALHAS):
            with pytest.raises(MapaIndisponivel):
                d.mapa.rota(Ponto(-10 - i / 10, -48), DESTINO)
        prov.erro = None
    else:
        prov.erro = ErroProvedorMapa(motivo)


# Resposta inválida ou status inesperado (ex.: 410 de host removido) também é indisponibilidade.
D2 = ["rede", "timeout", "http", "status", "formato", "auth", "limite", "teto", "disjuntor"]
D2.append("nao_configurado")


@pytest.mark.parametrize("motivo", D2)
def test_d2_aceita_o_texto_quando_o_servidor_constata(app, client, auth, repo, c, prov, motivo):  # type: ignore[no-untyped-def]
    _preparar(app, prov, motivo)
    r = criar(client, auth, c.sol, c.veiculo, trajeto="", trajeto_mapa=MAPA)
    assert r.status_code == 503
    assert _erro(r) == {
        "codigo": "trajeto_texto_necessario",
        "mensagem": MSG_DESCREVER,
        "campo": "trajeto",
    }
    assert repo.requisicoes == {}
    r = criar(client, auth, c.sol, c.veiculo, trajeto="x" * 501, trajeto_mapa=MAPA)
    assert r.status_code == 400
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == 201
    j = r.get_json()
    assert j["trajeto"] == DIGITADO and ACAO not in j["acoes_permitidas"]
    assert repo.trajetos == {}


@pytest.mark.parametrize(
    ("tipo", "status"),
    [("sem_rota", 422), ("recusada", 422), ("interno", 503)],
)
def test_d2_nao_vale_para_as_demais_falhas(client, auth, repo, c, prov, tipo, status):  # type: ignore[no-untyped-def]
    prov.erro = ErroProvedorMapa(tipo)
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == status and _erro(r)["codigo"] != "trajeto_texto_necessario"
    assert repo.requisicoes == {}


def test_d2_nao_vale_para_ocupado_nem_em_curso(app, client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    central = app.extensions["sisveiculos"].mapa
    central._em_curso.add(c.sol.id)
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == 429 and _erro(r)["codigo"] == "consulta_em_curso"
    app.extensions["sisveiculos"].mapa = CentralMapa(prov, vagas=1)
    assert app.extensions["sisveiculos"].mapa._vagas.acquire(blocking=False)
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, trajeto_mapa=MAPA)
    assert r.status_code == 503 and _erro(r)["codigo"] == "mapa_ocupado"
    assert repo.requisicoes == {}


@pytest.mark.parametrize("extra", [{}, {"trajeto_mapa": None}])
def test_sem_pontos_so_aceita_texto_com_o_mapa_fora_do_ar(client, auth, repo, c, prov, extra):  # type: ignore[no-untyped-def]
    h = auth(c.sol.id)
    cfg = client.get("/api/mapa/config", headers=h).get_json()
    assert cfg["texto_livre_permitido"] is False
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, **extra)
    assert r.status_code == 400 and _erro(r) == {
        "codigo": "trajeto_mapa_obrigatorio",
        "mensagem": MSG_ESCOLHER,
        "campo": "trajeto_mapa",
    }
    prov.erro = ErroProvedorMapa("http")
    for _ in range(CIRCUITO_FALHAS):  # falha isolada não basta: só o disjuntor aberto
        cfg = client.get("/api/mapa/config", headers=h).get_json()
        assert cfg["texto_livre_permitido"] is False
        r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, **extra)
        assert r.status_code == 400 and _erro(r)["codigo"] == "trajeto_mapa_obrigatorio"
        assert client.post("/api/mapa/buscar", headers=h, json={"q": "forum"}).status_code == 503
    cfg = client.get("/api/mapa/config", headers=h).get_json()
    assert cfg["texto_livre_permitido"] is True
    assert criar(client, auth, c.sol, c.veiculo, trajeto=" ", **extra).status_code == 503
    r = criar(client, auth, c.sol, c.veiculo, trajeto=DIGITADO, **extra)
    assert r.status_code == 201 and r.get_json()["trajeto"] == DIGITADO
    assert repo.trajetos == {}


COM_COORDENADAS = [
    "Casa −10.18412 até −48.33371",
    "lat 10.184 lon 48.333",
    "10.18412°",
    "https://maps.app.goo.gl/x",
]


@pytest.mark.parametrize("extra", [{}, {"trajeto_mapa": MAPA}])
@pytest.mark.parametrize("texto", COM_COORDENADAS)
def test_texto_da_reserva_recusa_coordenadas(app, client, auth, repo, c, prov, texto, extra):  # type: ignore[no-untyped-def]
    _preparar(app, prov, "nao_configurado")
    r = criar(client, auth, c.sol, c.veiculo, trajeto=texto, **extra)
    assert r.status_code == 400 and _erro(r) == {
        "codigo": "requisicao_invalida",
        "mensagem": MSG_TRAJETO_COORDENADAS,
        "campo": "trajeto",
    }
    assert repo.requisicoes == {}
    normal = "Quadra 104 Sul, Av. JK, 1500 até km 12,5 da TO-050"
    r = criar(client, auth, c.sol, c.veiculo, trajeto=normal, **extra)
    assert r.status_code == 201 and r.get_json()["trajeto"] == normal


@pytest.mark.parametrize("texto", COM_COORDENADAS)
def test_flag_desligada_aceita_o_texto_como_antes(client, auth, repo, c, prov, texto):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=False)
    r = criar(client, auth, c.sol, c.veiculo, trajeto=texto)
    assert r.status_code == 201 and r.get_json()["trajeto"] == texto


# ------------------------------------------------------------------ concorrência e flag
def test_concorrencia_pela_rpc_so_uma_persiste(app, repo, c, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    corrida: Any = SemPreChecagem(repo)
    svc = ServicoRequisicoes(corrida, mapa=ServicoMapa(corrida, d.mapa, d.config))
    perfis = [c.sol, c.outro]
    # Cache quente: as duas criações chegam juntas à RPC, sem disputar as vagas do provedor.
    d.mapa.reverter(EXATA)
    d.mapa.rota(APROXIMADA, DESTINO)
    largada = threading.Barrier(2)
    resultados: list[str] = []

    def tentar(perfil: Any) -> None:
        largada.wait()
        try:
            svc.criar(perfil, corpo(c.veiculo, trajeto_mapa=MAPA))
            resultados.append("ok")
        except VeiculoOcupado:
            resultados.append("ocupado")

    fios = [threading.Thread(target=tentar, args=(p,)) for p in perfis]
    for f in fios:
        f.start()
    for f in fios:
        f.join(10)
    assert sorted(resultados) == ["ocupado", "ok"]
    assert len(repo.requisicoes) == len(repo.trajetos) == 1
    assert set(repo.requisicoes) == set(repo.trajetos)


def test_flag_desligada_no_meio_do_caminho(client, auth, repo, c, prov, monkeypatch):  # type: ignore[no-untyped-def]
    original = repo.criar_requisicao_com_trajeto

    def desliga(*a: Any) -> Any:
        repo.config = replace(repo.config, trajeto_mapa=False)
        return original(*a)

    monkeypatch.setattr(repo, "criar_requisicao_com_trajeto", desliga)
    r = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA)
    assert r.status_code == 404 and _erro(r)["codigo"] == "recurso_desligado"
    assert repo.requisicoes == {} and repo.trajetos == {}


def test_ag047_traduzido_sem_repassar_o_texto_do_banco() -> None:
    e = erro_db("AG047", "texto bruto do banco")
    assert isinstance(e, RecursoDesligado) and "bruto" not in e.mensagem


# ------------------------------------------------------------------ detalhe e anti-IDOR
def test_detalhe(client, auth, c, prov):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    r = _detalhe(client, auth, c.sol, rid)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.get_json() == {
        "origem": {"rotulo": ORIGEM, "latitude": -10.184, "longitude": -48.334},
        "destino": {
            "rotulo": "Fórum de bPalmas",
            "latitude": DESTINO.latitude,
            "longitude": DESTINO.longitude,
        },
        "distancia_m": 12345,
        "duracao_s": 1500,
        "distancia_texto": "12,3 km",
        "duracao_texto": "25 min",
        "geometria": GEOMETRIA,
        "provedor": "falso",
    }


def test_idor_por_papel(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, motorista=True)
    mot, outro_mot = repo.novo_perfil("motorista"), repo.novo_perfil("motorista")
    vig = repo.novo_perfil("vigilante")
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    esperado = {c.sol: 200, c.outro: 404, c.aut: 200, c.adm: 200, vig: 404, mot: 404}
    for perfil, status in esperado.items():
        r = _detalhe(client, auth, perfil, rid)
        assert r.status_code == status, perfil.role
        if status == 404:
            assert "10.18" not in r.get_data(as_text=True)
    r = client.post(
        f"/api/requisicoes/{rid}/autorizar", headers=auth(c.aut.id), json={"motorista_id": mot.id}
    )
    assert r.status_code == 200
    # Autorizada: o vigilante e o motorista designado passam a ver; os demais seguem sem ver.
    for perfil, status in {vig: 200, mot: 200, outro_mot: 404, c.outro: 404}.items():
        assert _detalhe(client, auth, perfil, rid).status_code == status, perfil.role
    for perfil in (vig, mot, c.sol, c.aut, c.adm):
        assert ACAO in _ver(client, auth, perfil, rid)["acoes_permitidas"], perfil.role
    viagem = client.get(f"/api/motorista/viagens/{rid}", headers=auth(mot.id)).get_json()
    assert ACAO in viagem["acoes_permitidas"]
    assert client.get(f"/api/requisicoes/{rid}/trajeto-mapa").status_code == 401


def test_detalhe_sem_linha_e_id_invalido(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    prov.erro = ErroProvedorMapa("http")
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    r = _detalhe(client, auth, c.sol, rid)
    assert r.status_code == 404 and _erro(r)["codigo"] == "nao_encontrado"
    assert ACAO not in _ver(client, auth, c.sol, rid)["acoes_permitidas"]
    assert _detalhe(client, auth, c.sol, "x").status_code == 400


def test_flag_desligada_depois_esconde_sem_apagar(client, auth, repo, c, prov):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    repo.config = replace(repo.config, trajeto_mapa=False)
    r = _detalhe(client, auth, c.sol, rid)
    assert r.status_code == 404 and _erro(r)["codigo"] == "recurso_desligado"
    assert ACAO not in _ver(client, auth, c.sol, rid)["acoes_permitidas"]
    assert rid in repo.trajetos and _ver(client, auth, c.sol, rid)["trajeto"] == TEXTO


def test_falha_ao_consultar_nao_derruba_a_criacao(client, auth, repo, c, prov, monkeypatch):  # type: ignore[no-untyped-def]
    def quebra(_rid: str) -> Any:
        raise RuntimeError("ECO -10.18412")

    monkeypatch.setattr(repo, "resumo_trajeto", quebra)
    r = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA)
    assert r.status_code == 201 and ACAO not in r.get_json()["acoes_permitidas"]


# ------------------------------------------------------------------ webhook
BLOCO = {
    "origem": ORIGEM,
    "destino": "Fórum de bPalmas",
    "distancia_m": 12345,
    "duracao_s": 1500,
    "provedor": "falso",
}


@pytest.fixture
def grav() -> Gravador:
    return Gravador()


@pytest.fixture
def app_n(repo, auth_admin, storage, grav):  # type: ignore[no-untyped-def]
    app = montar_app(repo, grav, auth_admin, storage)
    app.extensions["sisveiculos"].mapa = CentralMapa(ProvedorMapaFalso())
    repo.config = replace(repo.config, trajeto_mapa=True)
    return app


def _ate_chegada(client, auth, c, **extra):  # type: ignore[no-untyped-def]
    rid = criar(client, auth, c.sol, c.veiculo, **extra).get_json()["id"]
    for nome in ("autorizar", "saida", "chegada"):
        assert acao(client, auth, c.aut, rid, nome).status_code == 200


def test_webhook_leva_so_a_allowlist_em_saida_e_chegada(app_n, auth, c, grav):  # type: ignore[no-untyped-def]
    _ate_chegada(app_n.test_client(), auth, c, trajeto_mapa=MAPA)
    por_evento = dict(grav.detalhes)
    for evento in ("requisicao.saida", "requisicao.chegada"):
        detalhes = por_evento[evento]
        assert detalhes is not None and detalhes["trajeto_mapa"] == BLOCO
    assert por_evento["requisicao.criada"] is None and por_evento["requisicao.autorizada"] is None
    # Regressão (D12): nada de coordenadas nem geometria em NENHUM evento.
    tudo = json.dumps(
        [grav.chamadas, grav.detalhes, grav.contatos, grav.resumos, grav.blocos],
        ensure_ascii=False,
        default=str,
    )
    for proibido in ("latitude", "longitude", "geometria", "-10.18", "-48.33", "-10.249"):
        assert proibido not in tudo
    assert json.dumps(GEOMETRIA) not in tudo


@pytest.mark.parametrize("caso", ["desligada", "sem_linha", "falha"])
def test_webhook_sem_bloco(app_n, auth, repo, c, grav, caplog, monkeypatch, caso):  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    client = app_n.test_client()
    rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
    acao(client, auth, c.aut, rid, "autorizar")
    if caso == "desligada":
        repo.config = replace(repo.config, trajeto_mapa=False)
    elif caso == "sem_linha":
        repo.trajetos.clear()
    else:

        def quebra(_rid: str) -> Any:
            raise RuntimeError("ECO -10.18412")

        monkeypatch.setattr(repo, "resumo_trajeto", quebra)
    assert acao(client, auth, c.aut, rid, "saida").status_code == 200
    evento, detalhes = grav.detalhes[-1]
    assert evento == "requisicao.saida" and detalhes is not None  # o resto do evento segue
    assert "trajeto_mapa" not in detalhes
    assert "ECO" not in caplog.text and "10.18" not in caplog.text


# ------------------------------------------------------------------ logs e relatórios
def test_nada_sensivel_nos_logs(client, auth, repo, c, prov, caplog):  # type: ignore[no-untyped-def]
    with caplog.at_level(logging.DEBUG):
        rid = criar(client, auth, c.sol, c.veiculo, trajeto_mapa=MAPA).get_json()["id"]
        _detalhe(client, auth, c.sol, rid)
        outro = repo.novo_veiculo()
        for valor in (mapa("destino", rotulo="-10.18412, -48.33371"), mapa("origem", latitude=91)):
            criar(client, auth, c.sol, outro, trajeto_mapa=valor)
        for erro in (ErroProvedorMapa("http"), RuntimeError("ECO -10.18412")):
            prov.erro = erro
            valor = mapa("destino", latitude=-10.3)  # fora do cache
            criar(client, auth, c.sol, outro, trajeto="", trajeto_mapa=valor)
    for proibido in ("10.18", "48.33", "-10.249", "-10.3", "Minha casa", "ECO", GEOMETRIA):
        assert proibido not in caplog.text


def test_rotulos_de_auditoria() -> None:
    rotulos = dict(ACOES_AUDITORIA)
    assert rotulos["trajeto_mapa_registrado"] == "Trajeto no mapa registrado"
    assert rotulos["trajeto_mapa_expurgado"] == "Trajetos no mapa expurgados"


# ------------------------------------------------------------------ repositório real (mock)
def _repo_mock() -> tuple[SupabaseRepositorio, MagicMock]:
    r = SupabaseRepositorio.__new__(SupabaseRepositorio)
    cliente = MagicMock()
    r._c = cliente
    return r, cliente


DADOS = {
    "usuario_id": "u1",
    "nome_solicitante": "F",
    "unidade": "PU",
    "hora_saida": hora_saida_futura(),
    "trajeto": "t",
    "observacao": None,
    "veiculo_id": "v1",
}


def test_rpc_recebe_os_17_parametros_e_filtra_o_retorno() -> None:
    r, cliente = _repo_mock()
    retorno = {"id": "r1", "status": "solicitada", "coluna_futura": 1}
    cliente.rpc.return_value.execute.return_value = SimpleNamespace(data=retorno)
    trajeto = dict.fromkeys(CAMPOS_TRAJETO, 1)
    criada = r.criar_requisicao_com_trajeto({**DADOS, "status": "autorizada"}, trajeto)
    assert criada == {"id": "r1", "status": "solicitada"}
    nome, params = cliente.rpc.call_args.args
    assert nome == "criar_requisicao_com_trajeto" and len(params) == 17
    assert set(params) == {f"p_{x}" for x in (*CAMPOS_REQ_RPC, *CAMPOS_TRAJETO)}
    assert params["p_observacao"] is None and params["p_usuario_id"] == "u1"


def test_resumo_nem_le_coordenadas() -> None:
    r, cliente = _repo_mock()
    tabela = cliente.table.return_value
    consulta = tabela.select.return_value.eq.return_value.limit.return_value.execute
    consulta.return_value = SimpleNamespace(data=[])
    assert r.resumo_trajeto("r1") is None
    cliente.table.assert_called_with("requisicoes_trajetos")
    colunas = tabela.select.call_args.args[0].split(",")
    assert tuple(colunas) == CAMPOS_TRAJETO_RESUMO
    assert not any("latitude" in x or "longitude" in x or x == "geometria" for x in colunas)
