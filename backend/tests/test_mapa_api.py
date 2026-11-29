"""Endpoints /api/mapa: flag, papéis, validações, erros, limites e configuração do servidor."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

import pytest

from app.config import Config
from app.mapa.central import CentralMapa
from app.mapa.provedores import Endereco, ErroProvedorMapa, Ponto, Rota
from app.services.admin_configuracoes import MSG_MAPA_SEM_CHAVE
from app.services.mapa import texto_distancia, texto_duracao
from tests.fakes_mapa import GEOMETRIA, ProvedorMapaFalso

A = {"rotulo": "Sede", "latitude": -10.18412, "longitude": -48.33371}
B = {"rotulo": "Fórum", "latitude": -10.24915, "longitude": -48.32428}
CORPOS: dict[str, Any] = {
    "buscar": {"q": "forum"},
    "reverter": {"latitude": -10.18412, "longitude": -48.33371},
    "rota": {"origem": A, "destino": B},
}
ROTAS = list(CORPOS)
CHAVE = "chave-falsa-de-teste-0123456789"


@pytest.fixture
def prov(app, repo) -> ProvedorMapaFalso:  # type: ignore[no-untyped-def]
    p = ProvedorMapaFalso()
    app.extensions["sisveiculos"].mapa = CentralMapa(p)
    repo.config = replace(repo.config, trajeto_mapa=True)
    return p


@pytest.fixture
def h(auth, repo):  # type: ignore[no-untyped-def]
    return auth(repo.novo_perfil("solicitante").id)


def post(client, h, rota: str, corpo: Any = None):  # type: ignore[no-untyped-def]
    return client.post(f"/api/mapa/{rota}", headers=h, json=corpo or CORPOS[rota])


def _cod(r) -> str:  # type: ignore[no-untyped-def]
    return r.get_json()["erro"]["codigo"]


# ------------------------------------------------------------------ contrato
def test_buscar(client, h, prov):  # type: ignore[no-untyped-def]
    r = post(client, h, "buscar", {"q": "  Fórum\n de   Palmas "})
    assert r.status_code == 200
    item = {"rotulo": "Fórum de Palmas", "latitude": -10.18, "longitude": -48.33}
    assert r.get_json() == {"itens": [item]}
    assert prov.chamadas == [("buscar", "Fórum de Palmas", 5, 5.0, None)]
    assert r.headers["Cache-Control"] == "no-store"


def test_busca_com_foco_aproximado_no_cache_e_no_provedor(client, h, prov):  # type: ignore[no-untyped-def]
    for foco in (
        {"latitude": -10.18412, "longitude": -48.33371},
        {"latitude": -10.18399, "longitude": -48.33001},  # igual a 2 casas
        {"latitude": -10.25, "longitude": -48.33},
        None,  # sem foco: o provedor usa a sede
    ):
        assert post(client, h, "buscar", {"q": "forum", "foco": foco}).status_code == 200
    focos = [c[4] for c in prov.chamadas]
    assert focos == [Ponto(-10.18, -48.33), Ponto(-10.25, -48.33), None]


@pytest.mark.parametrize(
    ("endereco", "rotulo"),
    [
        (Endereco("Alameda 5", "Quadra 104 Sul", "Palmas"), "Alameda 5, Quadra 104 Sul, Palmas"),
        (Endereco("Quadra 104 Sul", "quadra 104 sul", "Palmas"), "Quadra 104 Sul, Palmas"),
        (Endereco(None, "Plano Diretor Sul", "Palmas"), "Plano Diretor Sul, Palmas"),
        (Endereco(None, None, "Palmas"), "Palmas"),
        (Endereco("-10.18412, -48.33371", None, "Palmas"), "Palmas"),
        (Endereco("-10.18412, -48.33371", None, None), None),
        (None, None),
    ],
)
def test_reverter(client, h, prov, endereco, rotulo):  # type: ignore[no-untyped-def]
    prov.endereco = endereco
    assert post(client, h, "reverter").get_json() == {"rotulo": rotulo}


def test_reverter_na_sede_usa_o_rotulo_dela(app, client, h, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(
        d.config,
        mapa_sede_rotulo="Sede da AGU",
        mapa_sede_lat="-10.18412",
        mapa_sede_lon="-48.33371",
    )
    assert post(client, h, "reverter").get_json() == {"rotulo": "Sede da AGU"}
    assert prov.chamadas == []
    perto = {"latitude": -10.18414, "longitude": -48.33371}  # igual a 3 casas, mas não é a sede
    assert post(client, h, "reverter", perto).get_json()["rotulo"].startswith("Alameda 5")


def test_rota(client, h, prov):  # type: ignore[no-untyped-def]
    r = post(client, h, "rota")
    assert r.status_code == 200
    assert r.get_json() == {
        "distancia_m": 12345,
        "duracao_s": 1500,
        "distancia_texto": "12,3 km",
        "duracao_texto": "25 min",
        "geometria": GEOMETRIA,
    }
    # só coordenadas chegam ao provedor (nem rótulo, nem usuário), com a origem aproximada
    assert prov.chamadas == [("rota", Ponto(-10.184, -48.334), Ponto(-10.24915, -48.32428), 8.0)]


def test_cache_compartilhado_entre_usuarios(client, auth, repo, h, prov):  # type: ignore[no-untyped-def]
    outro = auth(repo.novo_perfil("autorizador").id)
    assert post(client, h, "rota").status_code == post(client, outro, "rota").status_code == 200
    assert len(prov.chamadas) == 1


@pytest.mark.parametrize(
    ("metros", "texto"),
    [(0, "0 m"), (999, "999 m"), (1000, "1,0 km"), (99_949, "99,9 km"), (123_456, "123 km")],
)
def test_texto_distancia(metros: int, texto: str) -> None:
    assert texto_distancia(metros) == texto


@pytest.mark.parametrize(
    ("segundos", "texto"),
    [(0, "1 min"), (1500, "25 min"), (3600, "1 h"), (3900, "1 h 05 min"), (3590, "1 h")],
)
def test_texto_duracao(segundos: int, texto: str) -> None:
    assert texto_duracao(segundos) == texto


# ------------------------------------------------------------------ configuração
def test_config_sem_sede(client, h, prov):  # type: ignore[no-untyped-def]
    assert client.get("/api/mapa/config", headers=h).get_json() == {
        "origem_padrao": None,
        "limites": {
            "consulta_min": 3,
            "consulta_max": 150,
            "resultados_max": 5,
            "rotulo_max": 150,
            "distancia_max_km": 500,
            "precisao_max_m": 1000,
        },
        "texto_livre_permitido": False,
    }


def test_config_com_sede_e_sem_chave(app, client, h, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(
        d.config,
        ors_api_key=CHAVE,
        mapa_sede_rotulo="Sede da AGU",
        mapa_sede_lat="-10.18",
        mapa_sede_lon="-48.33",
    )
    r = client.get("/api/mapa/config", headers=h)
    origem = {"rotulo": "Sede da AGU", "latitude": -10.18, "longitude": -48.33}
    assert r.get_json()["origem_padrao"] == origem
    assert CHAVE not in r.get_data(as_text=True)


def test_config_do_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    for nome in ("MAPA_PROVEDOR", "ORS_API_KEY", "MAPA_TETO_DIARIO_ROTA"):
        monkeypatch.delenv(nome, raising=False)
    padrao = Config.from_env()
    assert padrao.mapa_provedor == "openrouteservice" and not padrao.mapa_configurado()
    assert padrao.mapa_teto_diario_rota == 1500
    monkeypatch.setenv("ORS_API_KEY", CHAVE)
    monkeypatch.setenv("MAPA_TETO_DIARIO_ROTA", "10")
    cfg = Config.from_env()
    assert cfg.mapa_configurado() and cfg.mapa_teto_diario_rota == 10
    assert CHAVE not in repr(cfg)


@pytest.mark.parametrize(
    "campos",
    [
        {"mapa_provedor": "https://mau.exemplo"},
        {"ors_api_key": "curta"},
        {"ors_api_key": CHAVE + "\r\nX: y"},
        {"mapa_sede_rotulo": "Sede"},
        {"mapa_sede_rotulo": "Sede", "mapa_sede_lat": "-91", "mapa_sede_lon": "0"},
        {"mapa_sede_rotulo": "Sede", "mapa_sede_lat": "nan", "mapa_sede_lon": "0"},
        {"mapa_sede_rotulo": "Sede", "mapa_sede_lat": "-10,18", "mapa_sede_lon": "0"},
    ],
)
def test_config_invalida_falha_cedo_sem_ecoar(campos: dict[str, str]) -> None:
    base = Config(
        supabase_url="https://p.supabase.co",
        supabase_service_role_key="x",
        jwks_url="https://p.supabase.co/jwks",
        jwt_issuer="https://p.supabase.co/auth/v1",
    )
    base.validar_producao()
    with pytest.raises(RuntimeError) as e:
        replace(base, **campos).validar_producao()
    assert "mau.exemplo" not in str(e.value) and CHAVE not in str(e.value)


# ------------------------------------------------------------------ flag, login e papéis
def test_recurso_desligado(client, repo, h, prov):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=False)
    respostas = [post(client, h, rota) for rota in ROTAS]
    respostas.append(client.get("/api/mapa/config", headers=h))
    for r in respostas:
        assert r.status_code == 404 and _cod(r) == "recurso_desligado"
        assert r.get_json()["erro"]["mensagem"] == (
            "O trajeto no mapa está desligado nas Configurações."
        )
    assert prov.chamadas == []


def test_sem_token(client, prov):  # type: ignore[no-untyped-def]
    for rota in ROTAS:
        assert post(client, {}, rota).status_code == 401
    assert client.get("/api/mapa/config").status_code == 401
    assert prov.chamadas == []


@pytest.mark.parametrize("papel", ["solicitante", "autorizador", "admin", "vigilante"])
def test_papeis_que_criam_requisicao_acessam(client, auth, repo, prov, papel):  # type: ignore[no-untyped-def]
    h = auth(repo.novo_perfil(papel).id)
    assert [post(client, h, rota).status_code for rota in ROTAS] == [200] * 3
    assert client.get("/api/mapa/config", headers=h).status_code == 200


def test_motorista_nao_acessa(client, auth, repo, prov):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, motorista=True, motorista_registra=True)
    h = auth(repo.novo_perfil("motorista").id)
    for rota in ROTAS:
        r = post(client, h, rota)
        assert r.status_code == 403 and _cod(r) == "sem_permissao"
    assert client.get("/api/mapa/config", headers=h).status_code == 403
    assert prov.chamadas == []


@pytest.mark.parametrize("rota", ROTAS)
def test_get_nao_aceito(client, h, prov, rota):  # type: ignore[no-untyped-def]
    assert client.get(f"/api/mapa/{rota}?q=forum", headers=h).status_code == 405


# ------------------------------------------------------------------ validações
@pytest.mark.parametrize(
    ("rota", "corpo"),
    [
        ("buscar", [1]),
        ("buscar", {"texto": "forum"}),
        ("buscar", {"q": "forum", "extra": 1}),
        ("buscar", {"q": "ab"}),
        ("buscar", {"q": "   a   "}),
        ("buscar", {"q": "....."}),
        ("buscar", {"q": "a-?!"}),
        ("buscar", {"q": "x" * 151}),
        ("buscar", {"q": 123}),
        ("buscar", {"q": None}),
        ("buscar", {"q": "‮\u0000\u0007"}),
        ("buscar", {"q": "forum", "foco": "x"}),
        ("buscar", {"q": "forum", "foco": {"latitude": -10}}),
        ("buscar", {"q": "forum", "foco": {"latitude": 91, "longitude": 0}}),
        ("buscar", {"q": "forum", "foco": {"latitude": 0, "longitude": 0, "precisao": 1}}),
        ("reverter", {"latitude": -10}),
        ("reverter", {"latitude": 90.1, "longitude": 0}),
        ("reverter", {"latitude": 0, "longitude": -180.1}),
        ("reverter", {"latitude": "-10", "longitude": 0}),
        ("reverter", {"latitude": True, "longitude": 0}),
        ("reverter", {"latitude": float("nan"), "longitude": 0}),
        ("reverter", {"latitude": float("inf"), "longitude": 0}),
        ("reverter", {"latitude": 10**400, "longitude": 0}),
        ("reverter", {"latitude": 0, "longitude": 0, "rotulo": "x"}),
        ("rota", {"origem": A}),
        ("rota", {"origem": A, "destino": None}),
        ("rota", {"origem": A, "destino": "x"}),
        ("rota", {"origem": A, "destino": B, "distancia_m": 1}),
        ("rota", {"origem": A, "destino": {**B, "latitude": 91}}),
        ("rota", {"origem": A, "destino": {**B, "rotulo": "x" * 151}}),
        ("rota", {"origem": A, "destino": {**B, "rotulo": 5}}),
        ("rota", {"origem": A, "destino": {**B, "id": 5}}),
        ("rota", {"origem": A, "destino": {**A, "rotulo": "Outro"}}),
    ],
)
def test_entrada_invalida_400_sem_eco(client, h, prov, rota, corpo):  # type: ignore[no-untyped-def]
    r = post(client, h, rota, corpo)
    assert r.status_code == 400 and _cod(r) == "requisicao_invalida"
    texto = r.get_data(as_text=True)
    assert "10.18" not in texto and "48.33" not in texto and "xxx" not in texto
    assert prov.chamadas == []


def test_corpo_que_nao_e_json(client, h, prov):  # type: ignore[no-untyped-def]
    for rota in ROTAS:
        r = client.post(f"/api/mapa/{rota}", headers=h, data="{")
        assert r.status_code == 400 and _cod(r) == "requisicao_invalida"


def test_distancia_maxima_em_linha_reta_nem_chama_o_provedor(client, h, prov):  # type: ignore[no-untyped-def]
    longe = {"latitude": -23.55, "longitude": -46.63}
    r = post(client, h, "rota", {"origem": A, "destino": longe})
    assert r.status_code == 400 and _cod(r) == "distancia_maxima_excedida"
    assert "500 km" in r.get_json()["erro"]["mensagem"] and prov.chamadas == []


@pytest.mark.parametrize(("metros", "status"), [(500_000, 200), (500_001, 400)])
def test_distancia_maxima_da_rota(client, h, prov, metros, status):  # type: ignore[no-untyped-def]
    prov.resposta_rota = Rota(metros, 20_000, GEOMETRIA)
    assert post(client, h, "rota").status_code == status


# ------------------------------------------------------------------ falhas e limites
@pytest.mark.parametrize("rota", ROTAS)
@pytest.mark.parametrize("tipo", ["timeout", "rede", "auth", "limite", "http", "formato"])
def test_falha_do_provedor_503_fixo(client, h, prov, rota, tipo):  # type: ignore[no-untyped-def]
    prov.erro = ErroProvedorMapa(tipo)
    r = post(client, h, rota)
    assert r.status_code == 503
    assert r.get_json() == {
        "erro": {
            "codigo": "mapa_indisponivel",
            "mensagem": (
                "O serviço de mapa está indisponível no momento. Tente novamente mais tarde."
            ),
        }
    }


def test_sem_rota_422(client, h, prov):  # type: ignore[no-untyped-def]
    prov.erro = ErroProvedorMapa("sem_rota")
    r = post(client, h, "rota")
    assert r.status_code == 422 and _cod(r) == "rota_nao_encontrada"


def test_ligado_sem_chave_no_servidor_503(app, client, repo, h):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=True)
    assert app.extensions["sisveiculos"].mapa.configurado is False
    r = post(client, h, "buscar")
    assert r.status_code == 503 and _cod(r) == "mapa_indisponivel"


def test_limite_por_usuario_soma_as_operacoes(client, auth, repo, h, prov):  # type: ignore[no-untyped-def]
    codigos = [post(client, h, ROTAS[i % 3]).status_code for i in range(21)]
    assert codigos == [200] * 20 + [429]
    outro = auth(repo.novo_perfil("solicitante").id)
    assert post(client, outro, "buscar").status_code == 200  # limite é por usuário
    assert client.get("/api/mapa/config", headers=h).status_code == 200


@pytest.mark.parametrize("rota", ROTAS)
def test_recusada_422_fixo(client, h, prov, rota):  # type: ignore[no-untyped-def]
    prov.erro = ErroProvedorMapa("recusada")
    r = post(client, h, rota)
    assert r.status_code == 422 and _cod(r) == "consulta_recusada"


def test_limite_diario_por_usuario(app, client, auth, repo, h, prov):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(d.config, mapa_limite_usuario_dia=4)
    codigos = [post(client, h, ROTAS[i % 3]).status_code for i in range(5)]
    assert codigos == [200] * 4 + [429]
    outro = auth(repo.novo_perfil("solicitante").id)
    assert post(client, outro, "buscar").status_code == 200


def test_limite_diario_do_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAPA_LIMITE_USUARIO_DIA", raising=False)
    assert Config.from_env().mapa_limite_usuario_dia == 150
    monkeypatch.setenv("MAPA_LIMITE_USUARIO_DIA", "0")
    assert Config.from_env().mapa_limite_usuario_dia == 1


def test_uma_chamada_em_curso_por_usuario(app, client, repo, auth, prov):  # type: ignore[no-untyped-def]
    p = repo.novo_perfil("solicitante")
    central = app.extensions["sisveiculos"].mapa
    central._em_curso.add(p.id)  # como se houvesse uma chamada deste usuário em andamento
    for rota in ROTAS:
        r = post(client, auth(p.id), rota)
        assert r.status_code == 429 and _cod(r) == "consulta_em_curso"
        # O Flask-Limiter (RATELIMIT_HEADERS_ENABLED) sobrepõe o cabeçalho com a janela do
        # limite quando ela é maior: o cliente se guia pelo código do erro.
        assert int(r.headers["Retry-After"]) >= 2
    assert prov.chamadas == []


@pytest.mark.parametrize("rota", ROTAS)
def test_401_e_403_repetidos_sao_limitados_por_ip(app, client, auth, repo, prov, rota):  # type: ignore[no-untyped-def]
    d = app.extensions["sisveiculos"]
    d.config = replace(d.config, limite_padrao="4 per minute")
    motorista = auth(repo.novo_perfil("motorista").id)
    codigos = [post(client, cab, rota).status_code for cab in ({}, {}, motorista, motorista)]
    assert codigos == [401, 401, 403, 403]
    r = post(client, {}, rota)
    assert r.status_code == 429 and _cod(r) == "limite_excedido"
    assert post(client, motorista, rota).status_code == 429


def test_desligar_a_flag_limpa_o_cache(app, client, auth, adm, h, prov):  # type: ignore[no-untyped-def]
    for rota in ROTAS:
        post(client, h, rota)
    caches = app.extensions["sisveiculos"].mapa._caches.values()
    assert [len(c) for c in caches] == [1, 1, 1]
    url, cab = "/api/admin/configuracoes", auth(adm.id)
    assert client.put(url, headers=cab, json={"checklist": True}).status_code == 200
    assert [len(c) for c in caches] == [1, 1, 1]  # só desligar o mapa limpa
    assert client.put(url, headers=cab, json={"trajeto_mapa": False}).status_code == 200
    assert [len(c) for c in caches] == [0, 0, 0]


def test_nada_sensivel_nos_logs(client, h, prov, caplog):  # type: ignore[no-untyped-def]
    with caplog.at_level(logging.DEBUG):
        for erro in (None, ErroProvedorMapa("http"), RuntimeError("ECO -10.18412 termosecreto")):
            prov.erro = erro
            foco = {"latitude": -10.18412, "longitude": -48.33371}
            post(client, h, "buscar", {"q": f"termosecreto{type(erro).__name__}", "foco": foco})
            post(client, h, "reverter")
            post(client, h, "rota")
            post(client, h, "reverter", {"latitude": 99.18412, "longitude": -48.33371})
    for proibido in ("termosecreto", "10.18", "99.18", "48.33", "ECO", GEOMETRIA):
        assert proibido not in caplog.text


# ------------------------------------------------------------------ ligar a flag exige a chave
def test_nao_liga_sem_chave(client, auth, adm, repo):  # type: ignore[no-untyped-def]
    cab = auth(adm.id)
    r = client.put("/api/admin/configuracoes", headers=cab, json={"trajeto_mapa": True})
    assert r.status_code == 409 and _cod(r) == "mapa_nao_configurado"
    assert r.get_json()["erro"]["mensagem"] == MSG_MAPA_SEM_CHAVE
    assert repo.config.trajeto_mapa is False and repo.eventos == []


def test_ligado_sem_chave_pode_desligar_e_mexer_no_resto(client, auth, adm, repo):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=True)
    cab, url = auth(adm.id), "/api/admin/configuracoes"
    r = client.put(url, headers=cab, json={"trajeto_mapa": True, "checklist": True})
    assert r.status_code == 200  # sem mudança na flag do mapa
    item = next(i for i in r.get_json()["itens"] if i["chave"] == "trajeto_mapa")
    assert item["acoes_permitidas"] == ["desligar"]
    assert client.put(url, headers=cab, json={"trajeto_mapa": False}).status_code == 200
    assert repo.config.trajeto_mapa is False
