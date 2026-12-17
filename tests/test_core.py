import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import app as core
import knowledge_base as kb

L = kb.carregar_livros()


class Testes(unittest.TestCase):
    def tipo(self, p):
        return core.responder_estruturado(p, L, usar_ia=False)["tipo"]

    def test_saudacao_e_escopo(self):
        self.assertEqual(self.tipo("oi"), "saudacao")
        self.assertEqual(self.tipo("qual o melhor investimento"), "fora_escopo")
        self.assertEqual(self.tipo("xkzq blablabla"), "sem_info")

    def test_busca_por_genero(self):
        r = core.responder_estruturado("livro de terror assustador", L, usar_ia=False)
        self.assertEqual(r["livros"][0]["genero"], "Terror")

    def test_excluir_id(self):
        r = core.responder_estruturado("fantasia com magia", L, excluir_id=1, usar_ia=False)
        self.assertNotIn(1, [l["id"] for l in r["livros"]])

    def test_parecidos_e_surpresa(self):
        p = kb.parecidos(1, L)
        self.assertTrue(p and all(l["id"] != 1 for l in p))
        self.assertIn(kb.surpresa(L)["id"], {l["id"] for l in L})

    def test_base_valida(self):
        ids = [l["id"] for l in L]
        self.assertEqual(len(ids), len(set(ids)))
        for l in L:
            self.assertTrue({"titulo", "autor", "genero", "tags", "sinopse", "nivel", "avaliacao"} <= set(l))


if __name__ == "__main__":
    unittest.main()


class TestesDb(unittest.TestCase):
    def test_lista_e_feedback(self):
        import os, tempfile
        os.environ["LIVROCERTO_DB"] = tempfile.mktemp()
        import importlib, db
        importlib.reload(db); db.iniciar()
        db.definir_lista("u1abcdef", 2); db.votar("u1abcdef", 3, -1)
        self.assertEqual(db.lista("u1abcdef"), [2])
        r = core.responder_estruturado("fantasia com magia", L, votos=db.votos("u1abcdef"), usar_ia=False)
        self.assertNotIn(3, [l["id"] for l in r["livros"]])
        db.registrar_sem_resposta("xyz"); self.assertEqual(db.sem_resposta()[0]["pergunta"], "xyz")


class TestesAuth(unittest.TestCase):
    def test_conta_e_perfil(self):
        import os, tempfile, importlib
        os.environ["LIVROCERTO_DB"] = tempfile.mktemp()
        import db
        importlib.reload(db); db.iniciar()
        a = db.criar_usuario("a@x.com", "Ana", "h", "s")
        self.assertTrue(db.usuario_por_id(a)["admin"])           # primeira conta vira admin
        self.assertFalse(db.usuario_por_id(db.criar_usuario("b@x.com", "Bia", "h", "s"))["admin"])
        self.assertIsNone(db.criar_usuario("a@x.com", "Dup", "h", "s"))
        db.definir_lista("visitante1", 5); db.migrar("visitante1", f"u{a}")
        self.assertEqual(db.lista(f"u{a}"), [5])
