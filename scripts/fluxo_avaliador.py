"""Reproduz os passos 1 a 11 do enunciado. Sobe e derruba sozinho os três serviços.

uv run python scripts/fluxo_avaliador.py              # com o Gemini
uv run python scripts/fluxo_avaliador.py --simulado   # sem chave, com o modelo falso dos testes
"""

import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

RAIZ = Path(__file__).resolve().parent.parent
BIN = Path(sys.executable).parent
MODULO_API = "testes_acessos.api_simulada" if "--simulado" in sys.argv else "acessos"
api = httpx.Client(base_url="http://localhost:8000", timeout=900)
nimbus = httpx.Client(base_url="http://localhost:8100", timeout=30)
falhas: list[str] = []


def ok(condicao: object, descricao: str) -> None:
    print(f"  {'ok    ' if condicao else 'FALHOU'} {descricao}", flush=True)
    if not condicao:
        falhas.append(descricao)


def porta_aberta(porta: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", porta)) == 0


def subir(porta: int, *comando: object) -> subprocess.Popen[bytes]:
    if porta_aberta(porta):
        raise SystemExit(f"A porta {porta} já está em uso. Pare o serviço que está nela e rode de novo.")
    processo = subprocess.Popen([str(c) for c in comando], cwd=RAIZ, stdout=subprocess.DEVNULL)
    for _ in range(300):
        if porta_aberta(porta):
            return processo
        if processo.poll() is not None:
            break
        time.sleep(0.1)
    processo.terminate()
    raise SystemExit(f"Nada respondeu na porta {porta}.")


def subir_api() -> subprocess.Popen[bytes]:
    return subir(8000, sys.executable, "-m", MODULO_API)


def abrir(texto: str) -> dict[str, Any]:
    inicio = time.monotonic()
    r = api.post("/pedidos", json={"texto": texto})
    ok(r.status_code == 201, f"201 em {time.monotonic() - inicio:.1f}s: {r.json().get('situacao')}")
    return r.json()


def responder(pedido: dict[str, Any], resposta: dict[str, Any]) -> httpx.Response:
    corpo = {"pendencia_id": (pedido["pendencia"] or {}).get("id", "nenhuma"), "resposta": resposta}
    return api.post(f"/pedidos/{pedido['pedido_id']}/respostas", json=corpo)


def espera(pedido: dict[str, Any], tipo: str) -> bool:
    return pedido["situacao"] == "aguardando_resposta" and (pedido["pendencia"] or {}).get("tipo") == tipo


def verificar(pessoa: str, *opcoes: str) -> None:
    saida = subprocess.run(
        [BIN / "nimbus-verificar", "--pessoa", pessoa, *opcoes], cwd=RAIZ, capture_output=True, text=True
    )
    ok(saida.returncode == 0, f"verificador: {pessoa} {' '.join(opcoes)}")
    if saida.returncode:
        print(saida.stdout, saida.stderr)


def perfil(time_: str, cargo: str, nivel: str) -> tuple[str, ...]:
    return ("--time", time_, "--cargo", cargo, "--nivel", nivel)


def estado(email: str) -> dict[str, Any]:
    return nimbus.get("/admin/estado", params={"email": email}).json()


def registro() -> list[dict[str, Any]]:
    return nimbus.get("/admin/registro").json()


def ligar_falhas(corpo: dict[str, Any]) -> None:
    nimbus.post("/admin/falhas", json=corpo).raise_for_status()


def ha_sobreposicao() -> bool:
    escritas = [c for c in registro() if not c["operacao"].startswith("listar")]
    return any(
        a["sistema"] != b["sistema"] and a["inicio"] < b["fim"] and b["inicio"] < a["fim"]
        for a in escritas
        for b in escritas
    )


def roteiro(processos: dict[str, subprocess.Popen[bytes]]) -> None:
    software = "engenheiro-de-software"
    print("1. Estado inicial")
    nimbus.post("/admin/reset").raise_for_status()
    ok(estado("marcos.vieira@nimbus.dev")["email"], "Marcos tem os acessos iniciais")

    print("2. Carla, pedido completo")
    carla = abrir("Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
    ok(carla["situacao"] == "concluido" and carla["pendencia"] is None, "concluiu sem pendência")
    verificar("carla.mendes@nimbus.dev", *perfil("risco", software, "pleno"))
    ok(ha_sobreposicao(), "sistemas diferentes com intervalos sobrepostos")

    print("3. Rodrigo, sem o time")
    rodrigo = abrir("Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
    vazio = {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    ok(espera(rodrigo, "dado_faltante"), "pendência dado_faltante")
    ok(estado("rodrigo.salles@nimbus.dev") == vazio, "nada criado")

    print("4. Rodrigo: Jurídico, depois Dados")
    rodrigo = responder(rodrigo, {"texto": "É do time Jurídico"}).json()
    ok(espera(rodrigo, "dado_faltante"), "continua esperando")
    ok(estado("rodrigo.salles@nimbus.dev") == vazio, "nada criado")
    ok(responder(rodrigo, {"texto": "É do time de Dados"}).json()["situacao"] == "concluido", "concluiu")
    verificar("rodrigo.salles@nimbus.dev", *perfil("dados", "analista-de-produto", "pleno"))

    print("5. Beatriz espera a gestora")
    beatriz = abrir("Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
    ok(espera(beatriz, "aprovacao") and "Sofia Arantes" in str(beatriz["pendencia"]), "aprovação com Sofia Arantes")
    atual = estado("beatriz.nunes@nimbus.dev")
    ok(atual["email"] and atual["times_github"] == ["plataforma"] and len(atual["canais"]) == 3, "comuns criados")
    ok("deploy-producao" not in str(atual) and "infraestrutura" not in str(atual), "sensíveis ausentes")

    print("6. Beatriz recusada")
    ok(responder(beatriz, {"aprovado": False}).json()["situacao"] == "concluido", "concluiu")
    verificar("beatriz.nunes@nimbus.dev", *perfil("plataforma", software, "senior"), "--sem-sensiveis")

    print("7. Tiago, com reinício da API")
    tiago = abrir("Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
    ok(espera(tiago, "aprovacao"), "pendência de aprovação")
    processos["api"].send_signal(signal.SIGINT)
    processos["api"].wait(30)
    processos["api"] = subir_api()
    ok(api.get(f"/pedidos/{tiago['pedido_id']}").json() == tiago, "pendência igual depois do reinício")
    ok(responder(tiago, {"aprovado": True}).json()["situacao"] == "concluido", "concluiu")
    verificar("tiago.prado@nimbus.dev", *perfil("plataforma", software, "senior"))
    antes = len(registro())
    ok(responder(tiago, {"aprovado": True}).status_code == 409 and len(registro()) == antes, "repetida: 409, nada muda")

    print("8. Renata, com falhas")
    ligar_falhas({"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}})
    renata = abrir("Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
    ok(renata["situacao"] == "concluido", "concluiu")
    verificar("renata.duarte@nimbus.dev", *perfil("pagamentos", "analista-de-produto", "junior"))
    ok(all(c["efeito"] != "duplicado" for c in registro()), "nenhum efeito duplicado no registro")

    print("9. Desligamento do Marcos")
    ligar_falhas({"chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"}})
    priscila = estado("priscila.alencar@nimbus.dev")
    ok(abrir("Desligamento do Marcos Vieira, último dia 30/04.")["situacao"] == "concluido", "concluiu")
    verificar("marcos.vieira@nimbus.dev", "--desligado")
    ok(estado("priscila.alencar@nimbus.dev") == priscila, "Priscila intacta")

    print("10. Desligamento da Priscila, com o e-mail fora do ar")
    ligar_falhas({"email": {"modo": "indisponivel", "vezes": 2}})
    ok(abrir("Desligamento da Priscila Alencar.")["situacao"] == "concluido", "concluiu")
    verificar("priscila.alencar@nimbus.dev", "--desligado")

    print("11. Trilha do Tiago")
    trilha = api.get(f"/pedidos/{tiago['pedido_id']}/trilha").json()
    ok(
        {"pedido_estruturado", "decisao_do_gestor", "chamada_sistema"} <= {i["etapa"] for i in trilha},
        "trilha completa",
    )
    ok((RAIZ / "var" / "diretorio-consultas.log").stat().st_size, "consultas ao diretório registradas")


def main() -> None:
    processos: dict[str, subprocess.Popen[bytes]] = {}
    try:
        processos["sistemas"] = subir(8100, BIN / "nimbus-sistemas")
        processos["diretorio"] = subir(8765, BIN / "nimbus-diretorio")
        processos["api"] = subir_api()
        roteiro(processos)
    finally:
        for processo in processos.values():
            processo.terminate()
        for processo in processos.values():
            processo.wait(30)
    print(f"\n{len(falhas)} falha(s)" if falhas else "\nTudo certo.")
    sys.exit(bool(falhas))


if __name__ == "__main__":
    main()
