"""
Servidor web do LivroCerto (apenas biblioteca padrão do Python).

    python src/server.py            # http://127.0.0.1:8000

Cada navegador manda um id anônimo em X-Uid; lista de leitura e feedback ficam no SQLite (src/db.py).
Rotas: GET / | /api/status | /api/livros[?genero&nivel] | /api/livros/<id> | /api/surpreenda | /api/lista
       POST /api/chat | /api/lista | /api/feedback | /api/admin/livros   DELETE /api/lista/<id>
       GET /api/admin/sem-resposta   (admin: header X-Admin = LIVROCERTO_ADMIN)
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as core
import db
import knowledge_base as kb
import llm_client

WEB = Path(__file__).resolve().parent.parent / "web"
ESTATICOS = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
             "/manifest.json": ("manifest.json", "application/manifest+json"),
             "/sw.js": ("sw.js", "text/javascript"), "/icon.svg": ("icon.svg", "image/svg+xml")}
LIVROS = kb.carregar_livros()
MAX_BODY = 10_000
LIMITE_POR_MIN = int(os.environ.get("LIVROCERTO_LIMITE", 30))
ADMIN = os.environ.get("LIVROCERTO_ADMIN", "")
ADMIN_EMAIL = os.environ.get("LIVROCERTO_ADMIN_EMAIL", "")
SEGREDO = (os.environ.get("LIVROCERTO_SECRET") or secrets.token_hex(32)).encode()  # defina para manter logins após reiniciar
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _hash(senha, salt):
    return hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(salt), 200_000).hex()


def token_criar(uid):
    corpo = f"{uid}.{int(time.time()) + 7 * 86400}"
    return corpo + "." + hmac.new(SEGREDO, corpo.encode(), "sha256").hexdigest()


def token_ler(tok):
    try:
        uid, exp, sig = tok.split(".")
        ok = hmac.compare_digest(sig, hmac.new(SEGREDO, f"{uid}.{exp}".encode(), "sha256").hexdigest())
        return int(uid) if ok and int(exp) > time.time() else None
    except ValueError:
        return None


def publico(u):
    return {"id": u["id"], "nome": u["nome"], "email": u["email"], "admin": u["admin"], "generos": json.loads(u["prefs"] or "[]")}
_trava, _acessos = threading.Lock(), {}
CAMPOS = {"titulo": str, "autor": str, "genero": str, "tags": list, "sinopse": str,
          "publico_alvo": str, "tempo_leitura": str, "nivel": str, "avaliacao": (int, float)}


def excedeu_limite(ip: str) -> bool:
    agora = time.time()
    with _trava:
        recentes = [t for t in _acessos.get(ip, []) if agora - t < 60] + [agora]
        _acessos[ip] = recentes
    return len(recentes) > LIMITE_POR_MIN


class Handler(BaseHTTPRequestHandler):
    def _enviar(self, status, corpo, tipo):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, dados, status=200):
        self._enviar(status, json.dumps(dados, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _usuario(self):
        a = self.headers.get("Authorization", "")
        uid = token_ler(a[7:]) if a.startswith("Bearer ") else None
        return db.usuario_por_id(uid) if uid else None

    def _uid(self):
        u = self._usuario()
        if u:
            return f"u{u['id']}"
        uid = self.headers.get("X-Uid", "")
        return uid if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", uid) else None

    def _corpo(self):
        tam = int(self.headers.get("Content-Length", 0))
        if not 0 < tam <= MAX_BODY:
            raise ValueError
        d = json.loads(self.rfile.read(tam))
        if not isinstance(d, dict):
            raise ValueError
        return d

    def _admin(self):
        u = self._usuario()
        if not (u and u["admin"]) and not (ADMIN and self.headers.get("X-Admin") == ADMIN):
            self._json({"erro": "não autorizado"}, 403)
            return False
        return True

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in ESTATICOS:
            nome, tipo = ESTATICOS[url.path]
            return self._enviar(200, (WEB / nome).read_bytes(), tipo)
        if url.path == "/api/status":
            return self._json({"modo": "ia" if llm_client.modo_ia_disponivel() else "local", "total_livros": len(LIVROS)})
        if url.path == "/api/health":
            return self._json({"ok": True})
        if url.path == "/api/livros":
            return self._json({"livros": kb.listar(LIVROS, q.get("genero", [""])[0], q.get("nivel", [""])[0]),
                               "generos": sorted({l["genero"] for l in LIVROS}),
                               "niveis": sorted({l["nivel"] for l in LIVROS})})
        if url.path == "/api/surpreenda":
            return self._json(kb.surpresa(LIVROS, q.get("genero", [""])[0]))
        if url.path == "/api/lista":
            uid = self._uid()
            ids = db.lista(uid) if uid else []
            por_id = {l["id"]: l for l in LIVROS}
            return self._json({"ids": ids, "livros": [por_id[i] for i in ids if i in por_id]})
        if url.path == "/api/auth/eu":
            u = self._usuario()
            return self._json(publico(u)) if u else self._json({"erro": "não autenticado"}, 401)
        if url.path == "/api/admin/resumo":
            return self._admin() and self._json(db.resumo())
        if url.path == "/api/admin/sem-resposta":
            return self._admin() and self._json({"perguntas": db.sem_resposta()})
        if url.path.startswith("/api/livros/"):
            try:
                lid = int(url.path.rsplit("/", 1)[1])
            except ValueError:
                return self._json({"erro": "id inválido"}, 400)
            livro = next((l for l in LIVROS if l["id"] == lid), None)
            if not livro:
                return self._json({"erro": "não encontrado"}, 404)
            return self._json({**livro, "parecidos": kb.parecidos(lid, LIVROS)})
        self._json({"erro": "não encontrado"}, 404)

    def do_DELETE(self):
        global LIVROS
        url, uid = urlparse(self.path), self._uid()
        if url.path.startswith("/api/admin/livros/"):
            if not self._admin():
                return
            try:
                lid = int(url.path.rsplit("/", 1)[1])
            except ValueError:
                return self._json({"erro": "id inválido"}, 400)
            LIVROS = [l for l in LIVROS if l["id"] != lid]
            kb.CAMINHO_PADRAO.write_text(json.dumps(LIVROS, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._json({"ok": True})
        if not url.path.startswith("/api/lista/") or not uid:
            return self._json({"erro": "requisição inválida"}, 400)
        try:
            db.definir_lista(uid, int(url.path.rsplit("/", 1)[1]), False)
        except ValueError:
            return self._json({"erro": "id inválido"}, 400)
        self._json({"ok": True})

    def do_POST(self):
        global LIVROS
        caminho, uid = urlparse(self.path).path, self._uid()
        try:
            d = self._corpo()
        except (ValueError, TypeError, json.JSONDecodeError):
            return self._json({"erro": "requisição inválida"}, 400)
        ids = {l["id"] for l in LIVROS}
        if caminho in ("/api/auth/registro", "/api/auth/login"):
            if excedeu_limite("auth:" + self.client_address[0]):
                return self._json({"erro": "muitas tentativas, aguarde"}, 429)
            email, senha = str(d.get("email", "")).strip().lower(), str(d.get("senha", ""))
            if caminho.endswith("registro"):
                nome = str(d.get("nome", "")).strip()[:60]
                if not (nome and EMAIL.fullmatch(email) and 8 <= len(senha) <= 200):
                    return self._json({"erro": "informe nome, e-mail válido e senha de 8+ caracteres"}, 400)
                salt = secrets.token_hex(16)
                novo = db.criar_usuario(email, nome, _hash(senha, salt), salt, ADMIN_EMAIL)
                if not novo:
                    return self._json({"erro": "e-mail já cadastrado"}, 409)
                u = db.usuario_por_id(novo)
            else:
                u = db.usuario_por_email(email)
                if not (u and hmac.compare_digest(u["hash"], _hash(senha, u["salt"]))):
                    return self._json({"erro": "e-mail ou senha incorretos"}, 401)
            if uid:
                db.migrar(uid, f"u{u['id']}")
            return self._json({"token": token_criar(u["id"]), "usuario": publico(u)}, 201 if caminho.endswith("registro") else 200)
        if caminho == "/api/perfil":
            u = self._usuario()
            if not u:
                return self._json({"erro": "não autenticado"}, 401)
            generos = [g for g in d.get("generos", []) if g in {l["genero"] for l in LIVROS}][:5]
            db.atualizar_perfil(u["id"], str(d.get("nome", u["nome"])).strip()[:60] or u["nome"], json.dumps(generos))
            return self._json(publico(db.usuario_por_id(u["id"])))
        if caminho in ("/api/lista", "/api/feedback"):
            lid = d.get("id")
            if not uid or not isinstance(lid, int) or lid not in ids:
                return self._json({"erro": "requisição inválida"}, 400)
            if caminho == "/api/lista":
                db.definir_lista(uid, lid, True)
            elif d.get("voto") in (-1, 1):
                db.votar(uid, lid, d["voto"])
            else:
                return self._json({"erro": "voto inválido"}, 400)
            return self._json({"ok": True})
        if caminho == "/api/admin/livros":
            if not self._admin():
                return
            if not all(isinstance(d.get(k), t) for k, t in CAMPOS.items()) or d["nivel"] not in ("iniciante", "intermediario", "avancado"):
                return self._json({"erro": "campos inválidos"}, 400)
            novo = {"id": max(ids) + 1, **{k: d[k] for k in CAMPOS}}
            livros = LIVROS + [novo]
            kb.CAMINHO_PADRAO.write_text(json.dumps(livros, ensure_ascii=False, indent=2), encoding="utf-8")
            LIVROS = livros
            return self._json(novo, 201)
        if caminho != "/api/chat":
            return self._json({"erro": "não encontrado"}, 404)
        if excedeu_limite(self.client_address[0]):
            return self._json({"erro": "muitas requisições, tente em instantes"}, 429)
        pergunta = str(d.get("mensagem", "")).strip()[:500]
        if not pergunta:
            return self._json({"erro": "requisição inválida"}, 400)
        historico = [str(m)[:500] for m in d.get("historico", [])][-4:]
        excluir = d.get("excluir_id") if isinstance(d.get("excluir_id"), int) else None
        r = core.responder_estruturado(pergunta, LIVROS, historico, excluir, votos=db.votos(uid) if uid else None,
                                    generos_pref=json.loads(self._usuario()["prefs"]) if self._usuario() else None)
        if r["tipo"] == "sem_info":
            db.registrar_sem_resposta(pergunta)
        self._json(r)


def main():
    db.iniciar()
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
