"""Persistência em SQLite (stdlib): lista de leitura, feedback e perguntas sem resposta."""
import os
import sqlite3
import time
from pathlib import Path

CAMINHO = Path(os.environ.get("LIVROCERTO_DB", Path(__file__).resolve().parent.parent / "data" / "livrocerto.db"))


def _con():
    c = sqlite3.connect(CAMINHO, timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def iniciar():
    with _con() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS lista(uid TEXT, livro_id INT, ts REAL, PRIMARY KEY(uid, livro_id));
        CREATE TABLE IF NOT EXISTS feedback(uid TEXT, livro_id INT, voto INT, ts REAL, PRIMARY KEY(uid, livro_id));
        CREATE TABLE IF NOT EXISTS sem_resposta(pergunta TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS usuarios(id INTEGER PRIMARY KEY, email TEXT UNIQUE, nome TEXT, admin INT, prefs TEXT, hash TEXT, salt TEXT, ts REAL);""")


def lista(uid):
    with _con() as c:
        return [r[0] for r in c.execute("SELECT livro_id FROM lista WHERE uid=? ORDER BY ts DESC", (uid,))]


def definir_lista(uid, livro_id, adicionar=True):
    with _con() as c:
        if adicionar:
            c.execute("INSERT OR IGNORE INTO lista VALUES(?,?,?)", (uid, livro_id, time.time()))
        else:
            c.execute("DELETE FROM lista WHERE uid=? AND livro_id=?", (uid, livro_id))


def votar(uid, livro_id, voto):
    with _con() as c:
        c.execute("INSERT OR REPLACE INTO feedback VALUES(?,?,?,?)", (uid, livro_id, voto, time.time()))


def votos(uid):
    with _con() as c:
        return dict(c.execute("SELECT livro_id, voto FROM feedback WHERE uid=?", (uid,)).fetchall())


def registrar_sem_resposta(pergunta):
    with _con() as c:
        c.execute("INSERT INTO sem_resposta VALUES(?,?)", (pergunta[:300], time.time()))


def sem_resposta(limite=100):
    with _con() as c:
        return [{"pergunta": p, "ts": t} for p, t in c.execute(
            "SELECT pergunta, ts FROM sem_resposta ORDER BY ts DESC LIMIT ?", (limite,))]


# ---- contas de usuário ----
def _usuario(r):
    return {"id": r[0], "email": r[1], "nome": r[2], "admin": bool(r[3]), "prefs": r[4], "hash": r[5], "salt": r[6]} if r else None


_COLS = "id,email,nome,admin,prefs,hash,salt"


def criar_usuario(email, nome, hash_, salt, admin_email=""):
    try:
        with _con() as c:
            primeiro = c.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0
            adm = int(bool(primeiro or (admin_email and email == admin_email.lower())))
            return c.execute("INSERT INTO usuarios(email,nome,admin,prefs,hash,salt,ts) VALUES(?,?,?,?,?,?,?)",
                             (email, nome, adm, "[]", hash_, salt, time.time())).lastrowid
    except sqlite3.IntegrityError:
        return None


def usuario_por_email(email):
    with _con() as c:
        return _usuario(c.execute(f"SELECT {_COLS} FROM usuarios WHERE email=?", (email,)).fetchone())


def usuario_por_id(uid):
    with _con() as c:
        return _usuario(c.execute(f"SELECT {_COLS} FROM usuarios WHERE id=?", (uid,)).fetchone())


def atualizar_perfil(uid, nome, prefs_json):
    with _con() as c:
        c.execute("UPDATE usuarios SET nome=?, prefs=? WHERE id=?", (nome, prefs_json, uid))


def migrar(origem, destino):
    """Leva lista e votos feitos como visitante para a conta recém-acessada."""
    with _con() as c:
        c.execute("UPDATE OR IGNORE lista SET uid=? WHERE uid=?", (destino, origem))
        c.execute("UPDATE OR IGNORE feedback SET uid=? WHERE uid=?", (destino, origem))


def resumo():
    with _con() as c:
        n = lambda t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return {"usuarios": n("usuarios"), "itens_em_listas": n("lista"), "votos": n("feedback"), "sem_resposta": n("sem_resposta")}
