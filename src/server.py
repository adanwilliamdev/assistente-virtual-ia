"""
Servidor web do LivroCerto (apenas biblioteca padrão do Python).

    python src/server.py            # http://127.0.0.1:8000
    PORT=5000 python src/server.py

Endpoints:  GET /  |  GET /api/status  |  GET /api/livros?genero=&nivel=  |  POST /api/chat
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as core
import knowledge_base as kb
import llm_client

PAGINA = Path(__file__).resolve().parent.parent / "web" / "index.html"
LIVROS = kb.carregar_livros()
MAX_BODY = 10_000
LISTA = Path(os.environ.get("LIVROCERTO_LISTA", Path(__file__).resolve().parent.parent / "data" / "lista.json"))
_trava, _acessos = threading.Lock(), {}
LIMITE_POR_MIN = int(os.environ.get("LIVROCERTO_LIMITE", 30))


def ler_lista() -> list[int]:
    try:
        return [i for i in json.loads(LISTA.read_text(encoding="utf-8")) if isinstance(i, int)]
    except (OSError, ValueError):
        return []


def salvar_lista(ids: list[int]):
    with _trava:
        LISTA.write_text(json.dumps(sorted(set(ids))), encoding="utf-8")


def excedeu_limite(ip: str) -> bool:
    """Rate limit simples por IP (janela de 60 s) para proteger o modo IA."""
    agora = time.time()
    with _trava:
        recentes = [t for t in _acessos.get(ip, []) if agora - t < 60] + [agora]
        _acessos[ip] = recentes
    return len(recentes) > LIMITE_POR_MIN


class Handler(BaseHTTPRequestHandler):
    def _enviar(self, status: int, corpo: bytes, tipo: str):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, dados, status: int = 200):
        self._enviar(status, json.dumps(dados, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            self._enviar(200, PAGINA.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/status":
            self._json({"modo": "ia" if llm_client.modo_ia_disponivel() else "local", "total_livros": len(LIVROS)})
        elif url.path == "/api/livros":
            q = parse_qs(url.query)
            livros = kb.listar(LIVROS, q.get("genero", [""])[0], q.get("nivel", [""])[0])
            self._json({
                "livros": livros,
                "generos": sorted({l["genero"] for l in LIVROS}),
                "niveis": sorted({l["nivel"] for l in LIVROS}),
            })
        elif url.path == "/api/health":
            self._json({"ok": True})
        elif url.path == "/api/lista":
            ids = set(ler_lista())
            self._json({"livros": [l for l in LIVROS if l["id"] in ids]})
        elif url.path == "/api/surpreenda":
            self._json(kb.surpresa(LIVROS, parse_qs(url.query).get("genero", [""])[0]))
        elif url.path.startswith("/api/livros/"):
            try:
                lid = int(url.path.rsplit("/", 1)[1].split("/")[0])
            except ValueError:
                return self._json({"erro": "id inválido"}, 400)
            livro = next((l for l in LIVROS if l["id"] == lid), None)
            if not livro:
                return self._json({"erro": "não encontrado"}, 404)
            self._json({**livro, "parecidos": kb.parecidos(lid, LIVROS)})
        else:
            self._json({"erro": "não encontrado"}, 404)

    def do_DELETE(self):
        url = urlparse(self.path)
        if not url.path.startswith("/api/lista/"):
            return self._json({"erro": "não encontrado"}, 404)
        try:
            lid = int(url.path.rsplit("/", 1)[1])
        except ValueError:
            return self._json({"erro": "id inválido"}, 400)
        salvar_lista([i for i in ler_lista() if i != lid])
        self._json({"ok": True})

    def do_POST(self):
        caminho = urlparse(self.path).path
        if caminho == "/api/lista":
            try:
                lid = int(json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), MAX_BODY))).get("id"))
            except (ValueError, TypeError, AttributeError):
                return self._json({"erro": "requisição inválida"}, 400)
            if not any(l["id"] == lid for l in LIVROS):
                return self._json({"erro": "livro inexistente"}, 404)
            salvar_lista(ler_lista() + [lid])
            return self._json({"ok": True})
        if caminho != "/api/chat":
            return self._json({"erro": "não encontrado"}, 404)
        if excedeu_limite(self.client_address[0]):
            return self._json({"erro": "muitas requisições, tente em instantes"}, 429)
        try:
            tamanho = int(self.headers.get("Content-Length", 0))
            if not 0 < tamanho <= MAX_BODY:
                raise ValueError
            dados = json.loads(self.rfile.read(tamanho))
            pergunta = str(dados.get("mensagem", "")).strip()[:500]
            if not pergunta:
                raise ValueError
            historico = [str(m)[:500] for m in dados.get("historico", [])][-4:]
            excluir = dados.get("excluir_id")
            excluir = excluir if isinstance(excluir, int) else None
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError):
            return self._json({"erro": "requisição inválida"}, 400)
        self._json(core.responder_estruturado(pergunta, LIVROS, historico, excluir))


def main():
    porta = int(os.environ.get("PORT", 8000))
    servidor = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), porta), Handler)
    modo = "IA (Claude)" if llm_client.modo_ia_disponivel() else "local"
    print(f"LivroCerto no ar em http://127.0.0.1:{porta}  (modo {modo}) — Ctrl+C para sair")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nAté a próxima leitura!")


if __name__ == "__main__":
    main()
