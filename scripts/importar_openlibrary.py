"""Importa livros da Open Library para data/livros.json (requer internet).
Uso: python scripts/importar_openlibrary.py "ficcao cientifica" 20"""
import json, sys, urllib.parse, urllib.request
from pathlib import Path

ARQ = Path(__file__).resolve().parent.parent / "data" / "livros.json"
assunto, qtd = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 20
url = "https://openlibrary.org/search.json?" + urllib.parse.urlencode(
    {"subject": assunto, "limit": qtd, "fields": "title,author_name,first_sentence,subject,number_of_pages_median,cover_i,ratings_average"})
dados = json.load(urllib.request.urlopen(url, timeout=20))["docs"]
livros = json.loads(ARQ.read_text(encoding="utf-8"))
titulos = {l["titulo"].lower() for l in livros}
prox = max(l["id"] for l in livros) + 1
for d in dados:
    if not d.get("author_name") or d["title"].lower() in titulos:
        continue
    pag = d.get("number_of_pages_median") or 300
    fs = d.get("first_sentence")
    livros.append({"id": prox, "titulo": d["title"], "autor": d["author_name"][0], "genero": assunto.capitalize(),
                   "tags": [s.lower() for s in d.get("subject", [])[:6]],
                   "sinopse": (fs[0] if isinstance(fs, list) else fs) or f"Livro de {assunto} de {d['author_name'][0]}.",
                   "publico_alvo": f"leitores de {assunto}",
                   "tempo_leitura": ("curto" if pag < 200 else "medio" if pag < 450 else "longo") + f" (cerca de {pag} paginas)",
                   "nivel": "intermediario", "avaliacao": round(d.get("ratings_average") or 4.0, 1),
                   "capa": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-M.jpg" if d.get("cover_i") else None})
    prox += 1
ARQ.write_text(json.dumps(livros, ensure_ascii=False, indent=2), encoding="utf-8")
print("Total na base:", len(livros))
