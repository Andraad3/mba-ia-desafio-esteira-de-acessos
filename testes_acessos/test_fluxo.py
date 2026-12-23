"""O workflow inteiro, no Runner do ADK, contra os serviços da Nimbus. Só o modelo é falso."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from acessos.api import criar_app
from acessos.servico import Esteira, PendenciaNaoExiste, RespostaInvalida
from testes_acessos.modelo_falso import interprete_falso

BEATRIZ = "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04."
CARLA = "Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03."
RODRIGO = "Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem."

Usar = Callable[..., Any]


@pytest.fixture
def usar(servicos: tuple[str, str], tmp_path: Path, nimbus: httpx.Client) -> Usar:
    """Cada chamada cria uma Esteira nova sobre os mesmos arquivos: é o que um reinício faz."""

    def executar(acao: Callable[[Esteira], Awaitable[Any]], *respostas: str) -> Any:
        async def rodar() -> Any:
            esteira = Esteira(tmp_path, *servicos, interprete_falso(*respostas))
            try:
                return await acao(esteira)
            finally:
                await esteira.fechar()

        return asyncio.run(rodar())

    return executar


def estado(nimbus: httpx.Client, email: str) -> dict[str, Any]:
    return nimbus.get("/admin/estado", params={"email": email}).json()


def escritas(nimbus: httpx.Client) -> list[dict[str, Any]]:
    return [c for c in nimbus.get("/admin/registro").json() if not c["operacao"].startswith("listar")]


def sem_duplicado(nimbus: httpx.Client) -> bool:
    return all(c["efeito"] not in ("duplicado", "ja_existia") for c in escritas(nimbus))


def etapas(esteira: Esteira, pedido_id: str) -> list[str]:
    return [i["etapa"] for i in esteira.trilha(pedido_id)]


def test_admissao_completa_em_paralelo(usar: Usar, nimbus: httpx.Client) -> None:
    pedido = usar(lambda e: e.abrir(CARLA))
    assert (pedido["situacao"], pedido["pendencia"]) == ("concluido", None)
    assert pedido["pedido"] == {
        "tipo": "admissao", "pessoa": "Carla Mendes", "time": "risco", "cargo": "engenheiro-de-software", "nivel": "pleno",
    }  # fmt: skip
    assert len(pedido["acessos"]["criados"]) == 8
    chamadas = escritas(nimbus)
    assert len(chamadas) == 8 and sem_duplicado(nimbus)
    inicios = [min(c["inicio"] for c in chamadas if c["sistema"] == s) for s in ("email", "github", "chat", "nuvem")]
    assert max(inicios) < min(c["fim"] for c in chamadas)


def test_pergunta_ate_ter_um_time_que_existe(usar: Usar, nimbus: httpx.Client) -> None:
    async def conversa(e: Esteira) -> Any:
        aberto = await e.abrir(RODRIGO)
        assert aberto["situacao"] == "aguardando_resposta" and aberto["pendencia"]["tipo"] == "dado_faltante"
        outro = await e.responder(aberto["pedido_id"], aberto["pendencia"]["id"], {"texto": "É do time Jurídico"})
        assert outro["situacao"] == "aguardando_resposta" and outro["pendencia"]["id"] != aberto["pendencia"]["id"]
        assert escritas(nimbus) == []
        with pytest.raises(PendenciaNaoExiste):
            await e.responder(aberto["pedido_id"], aberto["pendencia"]["id"], {"texto": "É do time de Dados"})
        return outro

    pendente = usar(conversa)
    fim = usar(
        lambda e: e.responder(pendente["pedido_id"], pendente["pendencia"]["id"], {"texto": "É do time de Dados"})
    )
    assert fim["situacao"] == "concluido" and fim["pedido"]["time"] == "dados"


def test_modelo_que_chuta_o_time_e_barrado(usar: Usar, nimbus: httpx.Client) -> None:
    chute = {
        "tipo": "admissao",
        "pessoa": "Joel Lima",
        "time": "dados",
        "cargo": "engenheiro-de-dados",
        "nivel": "pleno",
    }
    pedido = usar(lambda e: e.abrir("Admissão do Joel Lima, engenheiro de dados pleno"), json.dumps(chute))
    assert pedido["pendencia"]["tipo"] == "dado_faltante" and escritas(nimbus) == []


def test_modelo_vazio_ou_invalido_e_repetido(usar: Usar) -> None:
    assert usar(lambda e: e.abrir(CARLA), "", '{"tipo": "outra coisa"}')["situacao"] == "concluido"


def test_sensiveis_esperam_o_gestor_e_a_recusa_conclui(usar: Usar, nimbus: httpx.Client) -> None:
    pedido = usar(lambda e: e.abrir(BEATRIZ))
    assert pedido["pendencia"]["tipo"] == "aprovacao" and pedido["pendencia"]["gestor"]["nome"] == "Sofia Arantes"
    assert len(pedido["acessos"]["criados"]) == 8  # já aparecem enquanto espera
    antes = estado(nimbus, "beatriz.nunes@nimbus.dev")
    assert antes["times_github"] == ["plataforma"]
    fim = usar(lambda e: e.responder(pedido["pedido_id"], pedido["pendencia"]["id"], {"aprovado": False}))
    assert fim["situacao"] == "concluido" and estado(nimbus, "beatriz.nunes@nimbus.dev") == antes


def test_aprovacao_depois_do_reinicio_so_escreve_os_sensiveis(usar: Usar, nimbus: httpx.Client) -> None:
    pedido = usar(lambda e: e.abrir(BEATRIZ))
    pid, pendencia = pedido["pedido_id"], pedido["pendencia"]
    ja_escritas = len(escritas(nimbus))
    assert usar(_consultar(pid)) == pedido

    async def aprovar(e: Esteira) -> Any:
        with pytest.raises(RespostaInvalida):
            await e.responder(pid, pendencia["id"], {"aprovado": "sim"})
        fim = await e.responder(pid, pendencia["id"], {"aprovado": True})
        with pytest.raises(PendenciaNaoExiste):
            await e.responder(pid, pendencia["id"], {"aprovado": True})
        assert {"pedido_estruturado", "decisao_do_gestor", "chamada_sistema"} <= set(etapas(e, pid))
        return fim

    assert usar(aprovar)["situacao"] == "concluido"
    novas = escritas(nimbus)[ja_escritas:]
    assert {(c["sistema"], c["efeito"]) for c in novas} == {("github", "criado"), ("nuvem", "criado")} and len(
        novas
    ) == 2


@pytest.mark.parametrize("sistema", ["email", "github", "chat", "nuvem"])
@pytest.mark.parametrize("modo", ["indisponivel", "grava_e_falha"])
def test_falha_na_admissao_nao_duplica(usar: Usar, nimbus: httpx.Client, sistema: str, modo: str) -> None:
    """Perfil com sensíveis: a tentativa que falha não pode derrubar o pedido que espera o gestor."""
    nimbus.post("/admin/falhas", json={sistema: {"modo": modo, "vezes": 2}})
    pedido = usar(lambda e: e.abrir(BEATRIZ))
    assert pedido["situacao"] == "aguardando_resposta" and len(pedido["acessos"]["criados"]) == 8
    nimbus.post("/admin/falhas", json={sistema: {"modo": modo, "vezes": 2}})
    fim = usar(lambda e: e.responder(pedido["pedido_id"], pedido["pendencia"]["id"], {"aprovado": True}))
    assert fim["situacao"] == "concluido" and len(fim["acessos"]["criados"]) == 10
    assert sem_duplicado(nimbus)
    final = estado(nimbus, "beatriz.nunes@nimbus.dev")
    assert all(c["registros"] == 1 for c in final["canais"]) and all(
        p["atribuicoes"] == 1 for p in final["papeis_nuvem"]
    )


@pytest.mark.parametrize("modo", ["indisponivel", "grava_e_falha"])
def test_desligamento_com_falhas_nao_deixa_sobra(usar: Usar, nimbus: httpx.Client, modo: str) -> None:
    # Acessos que o perfil do Marcos não daria: um time alheio, um canal repetido e um papel fora da política.
    email = "marcos.vieira@nimbus.dev"
    nimbus.put(f"/github/times/infraestrutura/membros/{email}")
    nimbus.post("/chat/canais/risco/membros", json={"email": email})
    nimbus.post("/chat/canais/risco/membros", json={"email": email})
    nimbus.post("/nuvem/papeis", json={"email": email, "papel": "papel-antigo"})
    priscila = estado(nimbus, "priscila.alencar@nimbus.dev")
    nimbus.post("/admin/falhas", json={s: {"modo": modo, "vezes": 2} for s in ("email", "github", "chat", "nuvem")})

    pedido = usar(lambda e: e.abrir("Desligamento do Marcos Vieira, último dia 30/04."))

    assert pedido["situacao"] == "concluido"
    assert estado(nimbus, email) == {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    assert estado(nimbus, "priscila.alencar@nimbus.dev") == priscila
    revogados = {(a["sistema"], a["recurso"]) for a in pedido["acessos"]["revogados"]}
    assert {("email", "conta"), ("github", "infraestrutura"), ("nuvem", "papel-antigo")} <= revogados


def test_desligamento_de_desconhecido_pergunta(usar: Usar, nimbus: httpx.Client) -> None:
    pedido = usar(lambda e: e.abrir("Desligamento do Fulano Souza."))
    assert pedido["pendencia"]["tipo"] == "dado_faltante" and escritas(nimbus) == []


def test_contrato_http(servicos: tuple[str, str], nimbus: httpx.Client, tmp_path: Path) -> None:
    with TestClient(criar_app(lambda: Esteira(tmp_path, *servicos, interprete_falso()))) as api:
        aberto = api.post("/pedidos", json={"texto": BEATRIZ})
        corpo = aberto.json()
        assert aberto.status_code == 201
        assert list(corpo) == ["pedido_id", "situacao", "pendencia", "pedido", "acessos"]
        rota = f"/pedidos/{corpo['pedido_id']}"
        assert api.get(rota).json() == corpo
        assert all(list(i) == ["horario", "etapa", "detalhe"] for i in api.get(f"{rota}/trilha").json())
        resposta = {"pendencia_id": corpo["pendencia"]["id"], "resposta": {"aprovado": True}}
        assert api.post(f"{rota}/respostas", json={**resposta, "resposta": {}}).status_code == 422
        assert api.post(f"{rota}/respostas", json=resposta).status_code == 200
        assert api.post(f"{rota}/respostas", json=resposta).status_code == 409
        assert api.get("/pedidos/x").status_code == api.get("/pedidos/x/trilha").status_code == 404
        assert api.post("/pedidos/x/respostas", json=resposta).status_code == 404


def _consultar(pedido_id: str) -> Callable[[Esteira], Awaitable[Any]]:
    async def consultar(e: Esteira) -> Any:
        return e.consultar(pedido_id)

    return consultar
