# ============================================================
#  AGENTE.PY — Auto-modificação do Sofos
#
#  O que esse arquivo faz:
#  - Permite que o Sofos modifique seu próprio código
#  - Você pede uma mudança em linguagem natural
#  - O Sofos lê o código atual, gera uma versão nova com IA
#  - Mostra um preview da mudança e pede sua confirmação
#  - Só aplica após você aprovar (segurança!)
#  - Faz backup automático antes de qualquer mudança
#
#  Exemplo de comandos que ativam isso:
#    "adiciona um botão de screenshot no widget"
#    "muda a cor do título para verde"
#    "coloca um atalho Ctrl+V para ver a tela"
#
#  Dependências:
#    pip install ollama python-dotenv
# ============================================================

import os
import shutil
from datetime import datetime

import ollama
from dotenv import load_dotenv

from consciencia import contexto_auto_modificacao

load_dotenv()

# ── Configurações ─────────────────────────────────────────

OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODELO_TEXTO = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

# Pasta onde ficam os arquivos do projeto
# __file__ = caminho deste próprio arquivo (agente.py)
# dirname  = pasta onde ele está
PASTA_PROJETO = os.path.dirname(os.path.abspath(__file__))

# Arquivos que o Sofos tem permissão de modificar
# (por segurança, não listamos arquivos do sistema ou .env)
ARQUIVOS_EDITAVEIS = [
    "widget.py",
    "vision.py",
    "voz.py",
    "clique.py",
    "agente.py",
]

# Testado na prática (pedido trivial de uma linha em widget.py, 984 linhas):
# o modelo local, sobrecarregado pelo tamanho do arquivo, devolveu 21 linhas
# com comentários tipo "# ... código existente" no lugar do resto, em vez de
# reescrever tudo de verdade — silenciosamente destruiria 95% do arquivo se
# aplicado sem checagem (o preview do widget mostra só as 30 primeiras
# linhas, que pareceriam normais). RAZAO_MINIMA_TAMANHO_GERADO bloqueia esse
# caso; o efeito colateral é recusar também uma exclusão legítima muito
# grande de código — aceitável, o pedido pode ser refeito menor ou feito à
# mão, contra o risco de perder o arquivo inteiro sem perceber.
RAZAO_MINIMA_TAMANHO_GERADO = 0.7

# Palavras que ativam o modo de auto-modificação
GATILHOS_MODIFICACAO = [
    "adiciona", "adicione", "adicionar",
    "modifica", "modifique", "modificar",
    "muda", "mude", "mudar",
    "coloca", "coloque", "colocar",
    "cria", "crie", "criar",
    "remove", "remova", "remover",
    "atualiza", "atualize", "atualizar",
    "implementa", "implemente", "implementar",
    "insere", "insira", "inserir",
]

# Palavras que indicam que é sobre o código/interface
CONTEXTOS_CODIGO = [
    "botão", "janela", "widget", "cor", "código",
    "função", "feature", "funcionalidade", "menu",
    "atalho", "tema", "interface", "tela do sofos",
    "no sofos", "no widget", "no programa",
]


# ── Detecção de comando ───────────────────────────────────

def detectar_comando_modificacao(texto: str):
    """
    Verifica se o texto é um pedido de auto-modificação do código.

    Retorna:
        (True, instrucao, arquivo) se for modificação
        (False, "", "")           se não for

    Exemplos que retornam True:
        "adiciona um botão de screenshot no widget"
        "muda a cor do título para verde"
        "coloca um atalho de teclado para ver a tela"

    Exemplos que retornam False:
        "qual é a capital do Brasil?"
        "o que tem na minha tela?"
        "clica no YouTube"
    """
    texto_lower = texto.lower()

    tem_gatilho  = any(g in texto_lower for g in GATILHOS_MODIFICACAO)
    tem_contexto = any(c in texto_lower for c in CONTEXTOS_CODIGO)

    if tem_gatilho and tem_contexto:
        return True, texto, "widget.py"

    return False, "", ""


# ── Leitura e escrita de arquivos ─────────────────────────

def _ler_arquivo(nome_arquivo: str) -> str:
    """Lê o conteúdo de um arquivo do projeto."""
    caminho = os.path.join(PASTA_PROJETO, nome_arquivo)
    if not os.path.exists(caminho):
        raise FileNotFoundError(f"Arquivo não encontrado: {caminho}")
    with open(caminho, "r", encoding="utf-8") as f:
        return f.read()


def _fazer_backup(nome_arquivo: str) -> str:
    """
    Cria uma cópia de segurança do arquivo antes de modificar.

    O backup fica na mesma pasta com o nome:
        widget.py.backup_20260813_143022
                   ↑ data e hora

    Retorna o caminho do backup criado.
    """
    caminho_original = os.path.join(PASTA_PROJETO, nome_arquivo)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    caminho_backup = f"{caminho_original}.backup_{timestamp}"
    shutil.copy2(caminho_original, caminho_backup)
    print(f"  💾 Backup criado: {os.path.basename(caminho_backup)}")
    return caminho_backup


def _salvar_arquivo(nome_arquivo: str, conteudo: str):
    """Salva novo conteúdo em um arquivo do projeto."""
    caminho = os.path.join(PASTA_PROJETO, nome_arquivo)
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(conteudo)


def _extrair_codigo_da_resposta(resposta: str) -> str:
    """
    Extrai o código Python da resposta do modelo.

    O modelo geralmente responde com o código dentro de
    blocos markdown (```python ... ```). Esta função remove
    esses blocos e retorna só o código.

    Se não tiver bloco markdown, retorna a resposta inteira.
    """
    if "```python" in resposta:
        inicio = resposta.find("```python") + len("```python")
        fim = resposta.find("```", inicio)
        return resposta[inicio:fim].strip()

    if "```" in resposta:
        inicio = resposta.find("```") + 3
        fim = resposta.find("```", inicio)
        return resposta[inicio:fim].strip()

    # Sem bloco markdown — retorna tudo
    return resposta.strip()


# ── Geração da modificação ────────────────────────────────

def gerar_modificacao(instrucao: str, arquivo: str = "widget.py") -> str:
    """
    Usa o qwen2.5 para gerar uma versão modificada do arquivo.

    Processo:
    1. Lê o código atual do arquivo
    2. Manda para o Ollama com a instrução do usuário
    3. Extrai o código novo da resposta
    4. Retorna o código novo (sem aplicar ainda)

    Parâmetros:
        instrucao → o que o usuário quer mudar
        arquivo   → qual arquivo modificar (padrão: widget.py)

    Retorna:
        String com o novo código Python gerado
    """
    if arquivo not in ARQUIVOS_EDITAVEIS:
        raise ValueError(
            f"'{arquivo}' não está na lista de arquivos editáveis. "
            f"Arquivos permitidos: {ARQUIVOS_EDITAVEIS}"
        )

    print(f"\n  🔧 Lendo '{arquivo}'...")
    codigo_atual = _ler_arquivo(arquivo)

    print(f"  🤖 Gerando modificação com {MODELO_TEXTO}...")

    # Prompt para o modelo de linguagem
    prompt = f"""Você é um especialista em Python modificando o código do Sofos —
não um arquivo Python qualquer, mas uma peça de um sistema maior. Antes do
código, aqui está como o resto do sistema funciona, para a modificação não
quebrar uma convenção usada nos outros arquivos:

{contexto_auto_modificacao()}

CÓDIGO ATUAL ({arquivo}):
```python
{codigo_atual}
```

INSTRUÇÃO DO USUÁRIO:
{instrucao}

REGRAS IMPORTANTES:
1. Retorne APENAS o código Python completo e atualizado
2. Mantenha TODA a lógica existente que não foi pedido para mudar
3. Apenas adicione/modifique o que foi pedido na instrução
4. Respeite as convenções do projeto listadas acima
5. NÃO explique, NÃO adicione comentários extras, apenas o código
6. O código deve ser funcional e sem erros de sintaxe

Código atualizado:"""

    cliente = ollama.Client(host=OLLAMA_HOST)
    resposta = cliente.chat(
        model=MODELO_TEXTO,
        messages=[{"role": "user", "content": prompt}],
        options={"num_predict": 8000},  # permite respostas longas
    )

    codigo_novo = _extrair_codigo_da_resposta(resposta["message"]["content"])

    if len(codigo_novo) < len(codigo_atual) * RAZAO_MINIMA_TAMANHO_GERADO:
        raise ValueError(
            f"O código gerado para '{arquivo}' ficou muito menor que o original "
            f"({len(codigo_novo)} contra {len(codigo_atual)} caracteres) — sinal de que o "
            "modelo abreviou partes do arquivo (ex: comentários tipo '# ... código "
            "existente') em vez de reescrever tudo de verdade. Não é seguro aplicar isso. "
            "Tente um pedido menor e mais específico, ou edite esse trecho manualmente."
        )

    print(f"  ✓ Código gerado ({len(codigo_novo)} caracteres)")
    return codigo_novo


def aplicar_modificacao(arquivo: str, codigo_novo: str) -> str:
    """
    Aplica uma modificação: faz backup e salva o novo código.

    IMPORTANTE: Sempre chame gerar_modificacao() primeiro e
    mostre o resultado pro usuário antes de chamar esta função.

    Parâmetros:
        arquivo    → nome do arquivo a modificar
        codigo_novo → o novo código (retornado por gerar_modificacao)

    Retorna:
        Caminho do arquivo de backup criado
    """
    print(f"\n  ✍️ Aplicando modificação em '{arquivo}'...")

    # Faz backup antes de qualquer mudança
    caminho_backup = _fazer_backup(arquivo)

    # Salva o novo código
    _salvar_arquivo(arquivo, codigo_novo)

    print(f"  ✓ '{arquivo}' atualizado com sucesso!")
    print(f"  💡 Reinicie o widget para aplicar as mudanças: python widget.py")

    return caminho_backup


def restaurar_backup(caminho_backup: str, arquivo: str):
    """
    Restaura um backup caso algo dê errado.

    Uso:
        backup = aplicar_modificacao("widget.py", codigo_novo)
        # se o widget quebrar:
        restaurar_backup(backup, "widget.py")
    """
    shutil.copy2(caminho_backup, os.path.join(PASTA_PROJETO, arquivo))
    print(f"  ✓ '{arquivo}' restaurado do backup.")


# ── Teste direto ──────────────────────────────────────────
# python agente.py

if __name__ == "__main__":
    print("=" * 50)
    print("  Teste de auto-modificação — Sofos")
    print("=" * 50)
    print()

    print("Testando detecção de comandos...")
    testes = [
        "adiciona um botão de screenshot no widget",
        "muda a cor do título para verde",
        "qual é a capital do Brasil?",
        "clica no YouTube",
    ]

    for teste in testes:
        eh_mod, instrucao, arquivo = detectar_comando_modificacao(teste)
        if eh_mod:
            print(f"  ✓ '{teste[:40]}...' → MODIFICAÇÃO em {arquivo}")
        else:
            print(f"  - '{teste[:40]}' → não é modificação")
